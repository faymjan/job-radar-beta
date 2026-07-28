# Phase1 · 来源配置综合审计 (阶段1完成)

- 审计完成时间: 2026-07-29T02:46:34.237462
- 审计状态: 阶段1审计完成 (10来源+1pending), 待WorkBuddy-A manifest
- 仓库: /Users/faymeg/Projects/job-radar-beta-phase1-data
- 分支: workbuddy/phase1-data-release-isolation

## 一、来源清单确认

- **config.SOURCES (app/config.py:286): 10 个** (ALLOWED_SOURCES 源头)
- **sync_client.SOURCE_IDS: 10 个** (与 config.SOURCES 一致)
- **document_feeds.DOCUMENT_FEEDS: 6 个**
- **内置适配器: 0 个** (td1/td4/fs24/xiaolin)
- **第11来源: pending** (腾讯文档表格, URL已记录, 待WorkBuddy-A manifest)
- **字段映射 FIELD_KEYS: 12 个语义字段**

## 二、逐来源审计

| # | source_id | 类型 | 名称 | env_var | 适配器 | 解析器 | capability |
|---|---|---|---|---|---|---|---|
| 1 | wps_summary | document_feed | WPS·求职信息汇总表 | JOBRADAR_COLLECT_WPS_SUMMARY | DocumentFeedAdapter | parse_tabular_export | client_sync |
| 2 | td1 | unknown |  |  |  |  |  |
| 3 | td_spring26 | document_feed | 腾讯文档·2026届春招汇总表 | JOBRADAR_COLLECT_TD_SPRING26 | DocumentFeedAdapter | parse_tabular_export | client_sync |
| 4 | wps_foreign_june | document_feed | WPS·校招外企岗位六月指南 | JOBRADAR_COLLECT_WPS_FOREIGN_JUNE | DocumentFeedAdapter | parse_tabular_export | client_sync |
| 5 | fs24 | unknown |  |  |  |  |  |
| 6 | xiaolin | unknown |  |  |  |  |  |
| 7 | td4 | unknown |  |  |  |  |  |
| 8 | wps_foreign_july | document_feed | WPS·校招外企岗位7月指南 | JOBRADAR_COLLECT_WPS_FOREIGN_JULY | DocumentFeedAdapter | parse_tabular_export | client_sync |
| 9 | fs27_early | document_feed | 飞书·27届秋招提前批招聘信息汇总表 | JOBRADAR_COLLECT_FS27_EARLY | DocumentFeedAdapter | parse_tabular_export | client_sync |
| 10 | td27_delivery | document_feed | 腾讯文档·2027校招投递表 | JOBRADAR_COLLECT_TD27_DELIVERY | DocumentFeedAdapter | parse_tabular_export | client_sync |
| 11 | (pending) | 腾讯文档 | 第11来源 | (待定) | DocumentFeedAdapter | parse_tabular_export | client_sync |

## 三、安全机制 (HMAC/nonce/timestamp/idempotency_key)

| 项 | 实现 | 位置 |
|---|---|---|
| HMAC 算法 | `HMAC-SHA256` | sync_client.py sign_payload |
| HMAC 调用 | `secret.encode("utf-8"` | sync_client.py:154-156 |
| 规范化 | `json.dumps(sort_keys=True, separators=(',',':'), ensure_ascii=False) excluding 'signature'` | sync_client.py:153 |
| nonce 来源 | `os.urandom(16).hex()` | sync_client.py:218 |
| nonce 正则 | `^[A-Za-z0-9]{16,64}$ (server.py:2257 _NONCE_RE)` | server.py:2257 |
| nonce 防重放 | `sync_nonces (schema.sql:1504-1509, server.py:2337-2339 use_nonce, store.py:2877-2888 use_nonce, config.py:137 SYNC_NONCE_TTL=86400)` | sync_nonces 表 |
| timestamp | `int(time.time())` | sync_client.py:143 |
| timestamp 窗口 | `86400 (SYNC_NONCE_TTL, config.py:137)` | SYNC_NONCE_TTL |
| idempotency_key 默认 | `args.idempotency_key
        or f"{args.client_id}:{snap['sync_mode']}:{snap['generated_at']}"` | sync_client.py:219-221 |
| idempotency_key 覆盖 | `--idempotency-key CLI` | sync_client.py:275 |
| 全失败保护 | `True` | sync_client.py:214 |
| demo 拒绝 | `--demo 标记被服务端拒绝` | tasks.py:760-763 |
| sync_mode | `['FULL_SNAPSHOT', 'INCREMENTAL']` | sync_client.py:139 |

## 四、dry-run 机制

| 入口 | 子命令/函数 | 目标DB | 备注 |
|---|---|---|---|
| app/source_migration_cli.py | dry-run,apply,rollback | SQLite (data/job-radar-beta.sqlite3) | 面向SQLite时代; PostgreSQL需走source_orchestrator或新入口 |
| app/source_orchestrator.py | monitor_company_sources(dry_run=False, ...) | PostgreSQL (company_source_registry) | dry_run=True时不持久化, 不mark_company_source_processing |
| app/job_radar.py | enrich-jobs --dry-run; monitor-official --dry-run; monitor-ncss --dry-run; monitor-ats --dry-run; company-sources-monitor --dry-run; beta-readiness-backfill --dry-run; import-official-details --dry-run (待确认) | PostgreSQL (DATABASE_URL) | 主CLI |

## 五、last_known_good 保护

- 显式字符串: server.py=False, store.py=False, tasks.py=False
- **语义实现** (6项):
  - source_status 表承载: state/last_success_at/last_successful_snapshot_at/consecutive_failures/job_count/snapshot_tag
  - store.py:7647 注释: '表格清空不会删除历史公司资产'
  - source_orchestrator.py:234 注释: '失败或空快照不会清空历史岗位'
  - process_client_snapshot (tasks.py:785-809): unavailable/error 来源不参与 absence logic, 保留 job_count
  - sync_cron (tasks.py:1106-1141): 无新快照不重放旧快照, 仅记录 no_new_snapshot
  - SourceUnavailable 异常 (collectors/__init__.py:143): 来源不可读时抛出, 上层记录状态不伪造

- **source_status 基线** (26 行):
  - client_sync_sources: ['fs24(baseline_loaded,3304)', 'td4(baseline_loaded,562)', 'wps_summary(baseline_loaded,0)', 'xiaolin(baseline_loaded,10000)', 'wps_foreign_july(live_ok,1)', 'wps_foreign_june(live_ok,1)']
  - error_sources_with_preserved_job_count: ['td1(error,job_count=1567,consecutive_failures=3)', 'td_spring26(error,job_count=0,consecutive_failures=3)']
  - public_browser: ['td27_delivery(live_ok,0)']
  - public_ats_live: 10个 ats:* 来源 live_ok
  - public_ats_error: 4个 ats:workday:* error (consecutive_failures=4, job_count=0)
  - missing_from_source_status: ['fs27_early (新来源, 未建立基线)']

## 六、process_client_snapshot 核心 (tasks.py:747)

- Phase 1 验证: 785-809行: 验证来源状态, unavailable/error 不参与 absence logic
- Phase 2 导入: 811-897+行: BEGIN IMMEDIATE + advisory_xact_lock + stable_source_record_key + content_hash + source_record_ingest_policy + match_canonical_job
- 关键函数:
  - `store.stable_source_record_key(sid, source_record) - 稳定来源记录键(幂等基础)`
  - `store.source_record_content_hash(source_record) - 内容哈希(检测变化)`
  - `store.source_record_ingest_policy(sid, source_record) - 导入策略(INSERT/UPDATE)`
  - `store.match_canonical_job(sid, display_job, stable_key) - canonical匹配(EXACT_MATCH/HIGH_CONFIDENCE)`
  - `store.advisory_xact_lock('source_sync', sid) - PostgreSQL咨询锁(防死锁)`

## 七、PostgreSQL Migrations

- 版本: v0001, v0002, v0003, v0004, v0005, v0006, v0007, v0009, v0010, v0011, v0012, v0013, v0014, v0015, v0016
- 缺失: v0008 (跳过), v0017 (不存在)
- 最新: `v0016_recommendation_personality_phase1.py`

## 八、临时测试库 (jobradar_phase1_release_data_test)

- 名称: `jobradar_phase1_release_data_test` (含test ✓)
- 连接: `127.0.0.1:55441`
- 创建: CREATE DATABASE + pg_dump jobradar_local | psql (5秒完成)
- 表数: 92 | 大小: 376 MB
- 关键表行数验证:

| 表 | 行数 |
|---|---|
| jobs | 15397 |
| job_source_records | 17099 |
| employer_entities | 9771 |
| fusion_canonical_jobs | 1861 |
| company_public_summaries | 3084 |
| users | 28 |
| source_status | 26 |
| source_import_batches | 16 |
| job_source_occurrences | 17099 |
| source_company_leads | 2703 |

- 基线文件:
  - reports/phase1_baseline_before.txt (242行完整SQL输出)
  - scripts/phase1/phase1_baseline.json (结构化JSON)

## 九、第11来源 pending

- URL: https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=BB08J2
- 平台: 腾讯文档 | tab: BB08J2
- 状态: pending_manifest_from_workbuddy_a
- 拟用 source_id: td27_early_2 (待确认)

## 十、阶段1交付物

| 文件 | 用途 |
|---|---|
| reports/phase1_source_audit.json/md | 审计报告 |
| reports/phase1_baseline_before.txt | 导入前基线(242行) |
| scripts/phase1/phase1_baseline.json | 基线JSON(供validator) |
| scripts/phase1/phase1_validator.py | schema validator(8项) |
| scripts/phase1/phase1_diff_queries.sql | 差异查询SQL |
| scripts/phase1/phase1_refresh_flow.sh | 刷新流程脚本 |
| scripts/phase1/phase1_dry_run_guide.md | dry-run指南 |
| scripts/phase1/phase1_baseline.sql | 基线SQL |
| data/phase1_release/SOURCE_11_PENDING.md | 第11来源pending |

## 十一、下一步 (待 WorkBuddy-A manifest)

1. WorkBuddy-A 产出 manifest + 11来源快照 → phase1_validator.py 边到边验证
2. 逐来源 dry-run → 通过的实际导入临时库
3. phase1_refresh_flow.sh 刷新 → 验证幂等/回滚/nonce/idempotency/孤儿/唯一键
4. 输出逐来源差异 + 全局差异报告
5. 等 Codex PHASE1_PRODUCT_CLOSEOUT_CODE_READY → 合入 + migration + 测试门禁
6. 删除临时库 (temporary_database_remaining=0)
7. 备份 jobradar_local → 增量同步 → 启动38081验收
