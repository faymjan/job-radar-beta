# Phase1 阶段1 完成总结

> 完成时间: 2026-07-29 02:50 (Asia/Shanghai)
> 工作区: /Users/faymeg/Projects/job-radar-beta-phase1-data (独立worktree)
> 分支: workbuddy/phase1-data-release-isolation (基于 hotfix/beta-readiness-integration @ df322ce)
> 临时库: jobradar_phase1_release_data_test @ 127.0.0.1:55441 (含test, 已克隆, 已记录基线)

## 一、已完成的工作

### 阶段0: 环境基线检查与独立工作区建立
- ✅ 确认项目结构 (client_sync/app/scripts/tests/frontend)
- ✅ 确认 git 状态: 当前在 codex/product-closeout-20260729 分支 (HEAD=df322ce)
- ✅ 确认 PostgreSQL 55441 可达 (PG 18.4), 5432 可达但禁止连接
- ✅ 创建独立 worktree: /Users/faymeg/Projects/job-radar-beta-phase1-data
- ✅ 创建独立分支: workbuddy/phase1-data-release-isolation
- ✅ 不修改 Codex 分支, 不修改原工作区

### 阶段1: 来源审计 + 验证工具准备
- ✅ 审计 config.SOURCES (app/config.py:286): **10个来源** (与 sync_client.SOURCE_IDS 一致)
- ✅ 审计 document_feeds.DOCUMENT_FEEDS: 6个 + 内置适配器 4个 = 10个
- ✅ 审计 FIELD_KEYS: 12个语义字段
- ✅ 审计 HMAC/nonce/timestamp/idempotency_key (sync_client.py + server.py + store.py + config.py)
- ✅ 审计 dry-run 机制 (job_radar.py CLI 多子命令 + source_orchestrator + source_migration_cli)
- ✅ 审计 last_known_good 保护 (source_status 表承载 + 6项语义实现)
- ✅ 审计 process_client_snapshot 核心逻辑 (tasks.py:747, Phase1验证 + Phase2导入)
- ✅ 第11来源 pending (腾讯文档 URL已记录, 待WorkBuddy-A manifest)
- ✅ 准备 phase1_validator.py (8项边到边检查, 参数化)
- ✅ 准备 phase1_diff_queries.sql (逐来源 + 全局差异)
- ✅ 准备 phase1_refresh_flow.sh (reconcile/canonical/Hybrid/摘要/分层/排序)
- ✅ 准备 phase1_dry_run_guide.md (11来源 dry-run 命令)
- ✅ 准备 phase1_baseline.sql + phase1_baseline.json (导入前基线)

### 阶段3 (前置): 临时测试库创建与基线记录
- ✅ 创建 jobradar_phase1_release_data_test (含test, 满足测试守卫)
- ✅ pg_dump 克隆 jobradar_local (5秒完成, 92表, 376MB)
- ✅ 验证 10个关键表行数全部一致 (jobs=15397/job_source_records=17099/...)
- ✅ 记录导入前完整基线 (phase1_baseline_before.txt 242行 + phase1_baseline.json)

## 二、关键发现

### 1. 来源数量: 10个 + 1个pending = 11个
- 代码中 config.SOURCES = 10个 (与 sync_client.SOURCE_IDS 完全一致)
- 用户要求的"11来源" = 10个现有 + 1个新增腾讯文档表格
- 第11来源 URL: https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=BB08J2
- 第11来源 source_id 待 WorkBuddy-A manifest 提供

### 2. 安全机制完整
- HMAC-SHA256 签名 (client_id|timestamp|nonce|sha256(canon))
- nonce 防重放 (sync_nonces 表, SYNC_NONCE_TTL=86400秒, _NONCE_RE 正则)
- timestamp (int(time.time()) unix秒, 86400秒窗口)
- idempotency_key (默认 client_id:sync_mode:generated_at, 可CLI覆盖)
- 全失败保护 (exit 3, 不上传成功快照)
- demo 拒绝 (生产环境拒绝 demo 标记)

### 3. last_known_good 保护 (无显式字符串但有完整语义)
- source_status 表承载: state/last_success_at/last_successful_snapshot_at/consecutive_failures/job_count/snapshot_tag
- td1(error, job_count=1567保留), td_spring26(error, job_count=0)
- process_client_snapshot: unavailable/error 来源不参与 absence logic
- sync_cron: 无新快照不重放旧快照

### 4. fs27_early 不在 source_status 中
- 新来源, 未建立基线
- 首次导入时将建立 baseline

### 5. PostgreSQL 是默认后端
- config.py: DATABASE_BACKEND 默认 postgresql
- psycopg 3.2.9 + psycopg-pool 3.2.6
- db/ 目录有 postgres_backend 和 sqlite_backend

### 6. migrations 到 v0016
- v0001-v0007, v0009-v0016 (无 v0008, 无 v0017)
- 最新: v0016_recommendation_personality_phase1.py

## 三、当前阻塞点

### 阻塞1: 等待 WorkBuddy-A 产出 manifest + 11来源快照
- WorkBuddy-A 负责真实抓取表格并产出快照文件
- 当前工作区为空, 无任何 WorkBuddy-A 产物
- 产出后: 运行 phase1_validator.py 边到边验证 (8项检查)

### 阻塞2: 等待 Codex 返回 PHASE1_PRODUCT_CLOSEOUT_CODE_READY
- Codex 正在 codex/product-closeout-20260729 分支工作
- 当前 HEAD = df322ce
- 完成后: 合入最终integration, 应用migration, 重跑测试门禁

## 四、交付物清单 (worktree)

```
/Users/faymeg/Projects/job-radar-beta-phase1-data/
├── reports/
│   ├── phase1_source_audit.json       # 审计报告 (结构化)
│   ├── phase1_source_audit.md         # 审计报告 (Markdown, 122行)
│   └── phase1_baseline_before.txt     # 导入前基线 (242行)
├── scripts/
│   ├── phase1_audit_sources.py        # 审计脚本
│   └── phase1/
│       ├── phase1_validator.py        # schema validator (8项检查)
│       ├── phase1_diff_queries.sql    # 差异查询SQL
│       ├── phase1_refresh_flow.sh     # 刷新流程脚本
│       ├── phase1_dry_run_guide.md    # dry-run 指南
│       ├── phase1_baseline.sql        # 基线SQL
│       └── phase1_baseline.json       # 基线JSON
└── data/
    └── phase1_release/
        └── SOURCE_11_PENDING.md       # 第11来源 pending 信息
```

## 五、下一步 (解除阻塞后)

### 阶段2: WorkBuddy-A 文件边到边验证
```bash
python3 scripts/phase1/phase1_validator.py \
  --manifest <WorkBuddy-A manifest.json> \
  --inputs <快照目录> \
  --baseline scripts/phase1/phase1_baseline.json
```

### 阶段3: 11来源逐个 dry-run + 实际导入
- 逐来源 dry-run (不写入)
- 通过的实际导入临时库
- 任何来源失败不得回滚其他已成功来源

### 阶段3: 刷新流程
```bash
bash scripts/phase1/phase1_refresh_flow.sh
```

### 阶段3: 验证 (幂等/回滚/nonce/idempotency/孤儿/唯一键)
- 幂等: 同一批次再次执行后不重复新增
- 外键孤儿=0, 业务唯一键重复=0
- confirmed duplicate 不重复公开, POSSIBLE_MATCH 不强制合并
- 来源读取失败不清空 last known good

### 阶段4: 输出差异报告
- 逐来源: source rows before/after, 新增/更新/未变化/失活/关闭/保留/拒绝/失败/警告
- 全局: jobs/job_source_records/employer_entities/fusion_canonical_jobs/Hybrid/public companies/duplicate reduction/信息待补充/资格待确认/状态待确认

### 阶段5: 等 Codex 完成
- 合入 Codex 提交到 integration
- 应用全部新 migration
- 重跑 33/33, 69/69, 桌面, 移动端, 性能门禁
- 重新审计公司公开数量/前50/岗位前50/推荐结果

### 阶段6: 清理 + 生产同步
- 删除临时库 (temporary_database_remaining=0)
- 备份 jobradar_local 并验证
- 增量同步冻结批次到 jobradar_local
- 冻结 PHASE1_RELEASE_DATA_BASELINE
- 保持3个固定账号密码不变
- 启动38081供验收
- 返回 PHASE1_LATEST_DATA_READY_FOR_USER_ACCEPTANCE

## 六、安全纪律遵守

- ✅ 未向 jobradar_local 写入任何数据 (只读 pg_dump)
- ✅ 未改密码
- ✅ 未 provisioning (未运行 provision_test_accounts.py)
- ✅ 未连接 5432
- ✅ 未修改 Codex 分支
- ✅ 未修改原工作区
- ✅ 临时库名含 test
- ✅ 临时库将在任务完成/失败/中断后删除
