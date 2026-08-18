# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 命令行入口。

用法:
  python job_radar.py serve                 # 启动 HTTP 服务(需 SESSION/SIGN/CSRF 密钥)
  python job_radar.py migrate               # 仅执行数据库 migration
  python job_radar.py bootstrap             # 显式导入 baseline（不会由 serve 自动执行）
  python job_radar.py refresh-derived-data  # 显式刷新岗位/公司派生数据
  python job_radar.py initdb                # 仅建库
  python job_radar.py collect [--seed path] # 每日采集/差异/评分/shadow推送
  python job_radar.py create-invite EMAIL   # 生成一次性邀请码(首批账号)
  python job_radar.py backup [--out PATH] [--verify PATH]  # 仅 SQLite 迁移/兼容环境
  python job_radar.py health                # 探活(读写探针)
  python job_radar.py baseline-status       # 查看 live baseline 状态(建立时间/各来源/稳定计数)
  python job_radar.py establish-baseline    # 显式标记 live baseline 已建立(等价 reconcile 首次对齐)
  python job_radar.py shadow-run [N]        # 影子运行: 连续处理 N 次已暂存快照, 不发送邮件(默认 N=3)
  python job_radar.py normalize-openings     # 生成独立岗位候选(不自动核验)
  python job_radar.py ai-extract-openings    # AI提取模糊记录(仍只生成候选)
  python job_radar.py enrich-jobs             # 从公开官网页保守补全岗位字段
  python job_radar.py monitor-ats              # 同步已登记的公开 ATS 职位板
  python job_radar.py source-discovery          # 从现有申请链接发现待审核 ATS/官网来源
  python job_radar.py classify-graduate-jobs    # 旁路生成应届/往届资格与证据
  python job_radar.py graduate-inventory        # 生成用人单位和目标人群覆盖报告
  python job_radar.py catalog-audit             # 校验岗位库、公司库、来源注册表计数口径
  python job_radar.py translate-jobs           # 建立英文岗位中文检索缓存
  python job_radar.py cloud-source-monitor      # 验证 WPS/腾讯文档/飞书云端授权
  python job_radar.py monitor-public-documents  # 采集无需登录的公开文档表格
  python job_radar.py monitor-document-sources  # 七阶段监控已登记文档及动态 Sheet
  python job_radar.py data-fusion [--companies N] [--jobs N]  # 旁路融合岗位资产试运行
  python job_radar.py data-fusion-report  # 生成来源重叠、公司合并、岗位去重报告
  python job_radar.py duplicate-audit    # 全库重复、拆分与公开唯一岗位审计
  python job_radar.py publish-company-profiles --registry PATH  # 受控发布官方公司简介
  python job_radar.py beta-audit          # 生成 Beta 数量、可见性和混合读取审计
  python job_radar.py beta-readiness-backfill [--dry-run]  # 回填公开契约派生字段
  python job_radar.py provision-acceptance-accounts  # 幂等创建/更新三组固定验收账号
  python job_radar.py prepare-notifications     # 为 VIP 生成 HTML 邮件队列
  python job_radar.py send-notifications        # 发送到期的 HTML 邮件
  python job_radar.py profile-worker          # 独立进程消费画像评分队列
"""
import sys, os, argparse

import config
import store

def main():
    ap = argparse.ArgumentParser(prog="job_radar")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("serve")
    sub.add_parser("migrate")
    sub.add_parser("bootstrap")
    sub.add_parser("refresh-derived-data")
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
    p_company_sources = sub.add_parser(
        "monitor-company-sources", help="从公司来源注册表并发轮询全部已审核来源")
    p_company_sources.add_argument("--source", action="append", default=[],
                                   help="仅轮询指定 source_id，可重复传入")
    p_company_sources.add_argument("--limit", type=int, default=0,
                                   help="最多轮询来源数，0=全部")
    p_company_sources.add_argument("--workers", type=int, default=4,
                                   help="并发来源数，范围 1-8")
    p_company_sources.add_argument("--attempts", type=int, default=2,
                                   help="每个来源最多尝试次数，范围 1-4")
    p_company_sources.add_argument("--due-only", action="store_true",
                                   help="仅轮询已到计划时间的来源")
    p_company_sources.add_argument("--dry-run", action="store_true",
                                   help="仅验证公开接口和解析，不写入岗位")
    p_company_sources.add_argument("--no-normalize", action="store_true",
                                   help="同步后不运行确定性岗位拆分")
    sub.add_parser("source-discovery", help="从现有申请链接建立待审核来源候选池")
    p_graduate = sub.add_parser(
        "classify-graduate-jobs", help="旁路生成应届/往届资格证据，不改变线上展示")
    p_graduate.add_argument("--limit", type=int, default=0)
    p_inventory = sub.add_parser(
        "graduate-inventory", help="生成毕业生用人单位、来源和覆盖基线")
    p_inventory.add_argument("--output-dir", default=None)
    sub.add_parser("catalog-audit", help="输出岗位库、公司库和来源注册表一致性审计")
    p_translate = sub.add_parser("translate-jobs", help="为英文岗位建立中文检索与阅读缓存")
    p_translate.add_argument("--limit", type=int, default=200, help="本次最多处理数量(上限50000)")
    p_translate.add_argument("--ai", action="store_true",
                             help="使用已配置的低成本模型翻译官网要求；默认只用本地岗位词典")
    p_cloud_sources = sub.add_parser(
        "cloud-source-monitor", help="验证登录型文档的加密云端授权状态")
    p_cloud_sources.add_argument(
        "--provider", choices=("all", "wps", "tencent_docs", "feishu"), default="all")
    p_public_documents = sub.add_parser(
        "monitor-public-documents", help="采集无需登录的公开文档表格")
    p_public_documents.add_argument(
        "--source", action="append", default=[],
        help="仅采集指定 source_id，可重复传入；缺省采集全部公开文档")
    p_document_monitor = sub.add_parser(
        "monitor-document-sources",
        help="DISCOVER/FETCH/VALIDATE/DIFF/QUARANTINE/RECONCILE/PUBLISH")
    p_document_monitor.add_argument(
        "--manifest", default="",
        help="可选：运行已获取的动态文档/Sheet manifest")
    p_fusion = sub.add_parser(
        "data-fusion", help="把保留来源写入原始仓库并运行 bounded canonical job 融合")
    p_fusion.add_argument("--companies", type=int, default=100,
                          help="试运行公司数(默认100)")
    p_fusion.add_argument("--jobs", type=int, default=5000,
                          help="试运行生产岗位数上限(默认5000)")
    p_fusion.add_argument("--report-dir", default=None,
                          help="报告目录，默认仓库 reports/")
    p_fusion_report = sub.add_parser(
        "data-fusion-report", help="生成多来源重叠、公司合并和岗位去重报告")
    p_fusion_report.add_argument("--report-dir", default=None)
    p_duplicate = sub.add_parser(
        "duplicate-audit", help="全库重复、拆分与公开唯一岗位审计")
    p_duplicate.add_argument("--output", default=os.path.join(config.PROJECT_DIR,
                         "reports", "job_duplicate_audit.json"))
    p_profiles = sub.add_parser(
        "publish-company-profiles", help="通过证据校验发布官方公司简介")
    p_profiles.add_argument("--registry", required=True)
    p_profiles.add_argument("--actor", default="company_profile_batch")
    p_beta = sub.add_parser(
        "beta-audit", help="生成岗位数量、来源覆盖、未展示岗位和混合读取审计")
    p_beta.add_argument("--report-dir", default=None)
    p_contract = sub.add_parser(
        "beta-readiness-backfill", help="回填公司地点、岗位展示状态和资格 V2 派生字段")
    p_contract.add_argument("--dry-run", action="store_true")
    sub.add_parser("provision-acceptance-accounts",
                   help="幂等创建/更新三组固定验收账号；密码只从环境变量读取")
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
    sub.add_parser("profile-worker", help="独立进程消费画像评分队列")

    args = ap.parse_args()
    cmd = args.cmd or "serve"

    if cmd == "serve":
        config.require_secrets()
        import server
        server.serve()
        return

    if cmd == "profile-worker":
        config.require_secrets()
        store.init_db()
        import profile_worker
        profile_worker.run_forever()
        return

    if cmd == "migrate":
        config.require_secrets()
        print("migrate:", store.migrate_db())
        return

    if cmd == "bootstrap":
        config.require_secrets()
        store.migrate_db()
        import tasks
        new_n, unchanged_n, skipped = tasks.import_baseline()
        print(f"bootstrap: new={new_n} unchanged={unchanged_n} skipped_removed={skipped}")
        return

    if cmd == "refresh-derived-data":
        config.require_secrets()
        store.migrate_db()
        store.flag_web_clue_jobs()
        store.ensure_opening_candidates()
        summaries = store.refresh_company_public_summaries(limit=0)
        print("refresh-derived-data:", summaries)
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

    if cmd == "provision-acceptance-accounts":
        config.require_secrets()
        import provision_test_accounts
        summary = provision_test_accounts.provision_accounts()
        print(
            "acceptance account provisioning: "
            f"created={summary['created']} updated={summary['updated']} "
            f"unchanged={summary['unchanged']}"
        )
        for account in summary["accounts"]:
            print(
                " - {email} role={role} tier={membership_tier}".format(**account)
            )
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

    if cmd == "monitor-company-sources":
        config.require_secrets()
        store.init_db()
        import source_orchestrator, json as _json
        result = source_orchestrator.monitor_company_sources(
            limit=args.limit, source_ids=args.source, due_only=args.due_only,
            max_workers=args.workers, attempts=args.attempts, dry_run=args.dry_run,
            trigger_kind="cli", normalize=not args.no_normalize)
        if not args.dry_run:
            store.audit(
                None, "system", "company_source_registry_monitor",
                detail=f"eligible={result['eligible']} checked={result['checked']} "
                       f"healthy={result['healthy']} failed={result['failed']} "
                       f"found={result['found']} new={result['new']} changed={result['changed']}")
            import job_translation
            result["translations"] = job_translation.backfill(limit=50000, use_ai=False)
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("调度事实源为 company_source_registry；失败、空快照和骤降均保留历史岗位。")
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

    if cmd == "monitor-public-documents":
        config.require_secrets()
        store.init_db()
        import source_authorization, json as _json
        result = source_authorization.capture_public_sources(args.source)
        store.audit(
            None, "system", "public_document_monitor",
            detail=_json.dumps({
                "checked": result.get("checked", 0),
                "imported": len(result.get("imported") or []),
                "failed": len(result.get("failed") or []),
            }, ensure_ascii=False))
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "monitor-document-sources":
        config.require_secrets()
        store.init_db()
        import json as _json
        if args.manifest:
            with open(args.manifest, "r", encoding="utf-8") as handle:
                manifest = _json.load(handle)
            import source_monitor
            result = source_monitor.run_manifest(
                manifest, trigger_kind="scheduled_manifest")
        else:
            # 云端调度器不得自行打开腾讯/WPS/飞书登录态。登录型来源只由
            # Mac client_sync 上传快照；此入口无 manifest 时仅处理 staging 队列。
            import tasks
            result = tasks.sync_cron()
            result["captureBoundary"] = "client_sync_only"
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "data-fusion":
        config.require_secrets()
        store.init_db()
        import data_fusion, json as _json
        result = data_fusion.run_fusion(
            company_limit=args.companies, job_limit=args.jobs,
            report_dir=args.report_dir)
        store.audit(
            None, "system", "data_fusion_pilot",
            detail=_json.dumps({
                "companies": result.get("pilot", {}).get("companies", 0),
                "jobs": result.get("pilot", {}).get("jobs", 0),
                "canonicalJobs": result.get("pilot", {}).get("canonicalJobs", 0),
                "rawRecords": result.get("raw", {}).get("rows", 0),
            }, ensure_ascii=False))
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("融合资产层为旁路数据；既有表格导入、jobs 主键和线上展示未改变。")
        return

    if cmd == "data-fusion-report":
        config.require_secrets()
        store.init_db()
        import data_fusion, json as _json
        result = data_fusion.generate_reports(report_dir=args.report_dir)
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "duplicate-audit":
        config.require_secrets()
        store.init_db()
        import job_duplicate_audit
        print(__import__("json").dumps(
            job_duplicate_audit.write_report(args.output), ensure_ascii=False, indent=2))
        return

    if cmd == "publish-company-profiles":
        config.require_secrets()
        store.init_db()
        import company_profiles, json as _json
        with open(args.registry, encoding="utf-8") as handle:
            payload = _json.load(handle)
        profiles = payload.get("profiles", payload) if isinstance(payload, dict) else payload
        result = company_profiles.publish_official_profiles(profiles, actor=args.actor)
        store.audit(None, "system", "official_company_profile_publish",
                    detail=_json.dumps({key: result.get(key) for key in
                                        ("accepted", "rejected", "published")}, ensure_ascii=False))
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "beta-audit":
        config.require_secrets()
        store.init_db()
        import beta_readiness, json as _json
        result = beta_readiness.generate(args.report_dir)
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "beta-readiness-backfill":
        config.require_secrets()
        store.init_db()
        import beta_readiness_backfill
        connection = store.conn()
        try:
            result = beta_readiness_backfill.backfill(
                connection, execute=not args.dry_run, now=store.now_iso())
        finally:
            connection.close()
        import json as _json
        summary = {key: value for key, value in result.items()
                   if not key.endswith("Changes")}
        print(_json.dumps(summary, ensure_ascii=False, indent=2))
        return

    if cmd == "source-discovery":
        config.require_secrets()
        store.init_db()
        import source_registry, json as _json
        result = source_registry.discover_from_existing_jobs()
        store.audit(None, "system", "source_discovery_run",
                    detail=_json.dumps(result, ensure_ascii=False))
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "classify-graduate-jobs":
        config.require_secrets()
        store.init_db()
        import graduate_eligibility, json as _json
        if not config.ENABLE_GRADUATE_ELIGIBILITY_CLASSIFICATION:
            print("graduate eligibility classification disabled")
            return
        result = graduate_eligibility.classify_all(args.limit)
        store.audit(None, "system", "graduate_eligibility_classification",
                    detail=_json.dumps(result, ensure_ascii=False))
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "graduate-inventory":
        config.require_secrets()
        store.init_db()
        import graduate_inventory, json as _json
        result = graduate_inventory.generate(args.output_dir)
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "catalog-audit":
        config.require_secrets()
        store.init_db()
        import json as _json
        print(_json.dumps(store.get_catalog_consistency_audit(),
                          ensure_ascii=False, indent=2))
        return

    if cmd == "import-baseline":
        config.require_secrets()
        store.migrate_db()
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
        import backup
        try:
            backup._require_sqlite_backend()
        except RuntimeError as exc:
            raise SystemExit(str(exc))
        store.init_db()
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
