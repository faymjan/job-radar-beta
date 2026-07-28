# JobRadar 集成测试最终收口报告

**时间**: 2026-07-28 05:30 CST  
**分支**: hotfix/beta-readiness-integration  
**HEAD**: 5a4570a  
**黄金库**: 127.0.0.1:55441/jobradar_integration_v2_test

---

## 1. pg_dump 文件备份

- **路径**: `backups/jobradar_integration_v2_test_55441_20260728_045800.dump`
- **格式**: PostgreSQL custom (-Fc), gzip 压缩
- **大小**: 45.8 MB (48,076,253 bytes)
- **TOC 条目**: 466
- **备份时计数**: jobs=15397, employer_entities=9771, fusion_canonical_jobs=1861, job_source_records=17099

## 2. 实际启动命令 (脱敏)

```bash
# 后端 38081 (→ 55441 黄金库)
cd /Users/faymeg/Projects/job-radar-beta-integration/app
DATABASE_BACKEND=postgresql \
DATABASE_URL=postgresql://faymeg@127.0.0.1:55441/jobradar_integration_v2_test \
JOBRADAR_PORT=38081 JOBRADAR_BIND=127.0.0.1 \
SESSION_SECRET=*** SIGN_SECRET=*** CSRF_SECRET=*** SYNC_SECRET=*** \
SECURE_COOKIE=0 ENABLE_HYBRID_JOB_READ=1 \
python job_radar.py serve
# 启动横幅: [job-radar-beta] serving on 127.0.0.1:38081

# 前端 5175 (API 代理 → 38081)
cd frontend
JOBRADAR_API_TARGET=http://127.0.0.1:38081 pnpm dev:accept
# Vite v6.4.3 ready, http://127.0.0.1:5175/
```

## 3. 数据库身份检查

```
current_database       | inet_server_addr | inet_server_port
-----------------------+------------------+------------------
jobradar_integration_v2_test | 127.0.0.1        |            55441
```
55441 上确认 2 个 `jobradar` 应用连接 (后端连接池)。

## 4. Migration Status

全部 11 个 migration APPLIED, 无 CHECKSUM_MISMATCH:

| version | name | state |
|---------|------|-------|
| 0001 | initial_jobradar_schema | APPLIED |
| 0002 | runtime_sql_compatibility | APPLIED |
| 0003 | sqlite_snapshot_import_ledger | APPLIED |
| 0004 | long_text_unique_key_compatibility | APPLIED |
| 0005 | position_classifier_python_parity | APPLIED |
| 0006 | source_record_current_identity | APPLIED |
| 0007 | company_key_unicode_parity | APPLIED |
| 0009 | position_classification_cache | APPLIED |
| 0010 | company_public_quality | APPLIED |
| 0011 | beta_readiness_contract | APPLIED |
| 0012 | graduate_eligibility_v2 | APPLIED |

## 5. Provisioning 两次结果

```
第一次: created=0 updated=3 unchanged=0  (密码更新, 画像字段未变)
第二次: created=0 updated=0 unchanged=3  ← 符合要求
```
三固定账号: 286512146@qq.com(user/free), chowyeeh@qq.com(user/vip), faymeg@qq.com(superadmin/vip)。未打印密码, 未覆盖画像。

## 6. PostgreSQL 集成测试

```
postgresql integration tests: ok
{'schemaMigrations': 11, 'legacyVisible': 2, 'hybridOverlays': 1,
 'sourceRecordDuplicates': 0, 'concurrentSourceClaims': 1,
 'nonceAccepted': 1, 'transactionRollback': True, 'foreignKeyOrphans': 0}
```
全部检查通过 (provision 幂等、schema、列契约、unicode parity、upsert、并发、nonce、回滚、FK 孤儿、fusion 保护)。

## 7. Snapshot API 关键数字

```
result: PASS
canonicalCompanies = 9771  ✓
visibleJobs (Hybrid total) = 16656  ✓
betaPublicCompanies = 3084  ✓
duplicate reduction = 245  ✓  (legacy 16901 - hybrid 16656 = 245)
filteredJobs = 8758
hybridRead.total = 16656
权限/治理/通知/推荐/登录会话: 全部 true
```

## 8. 单入口测试 + 69/69 三角色双端 QA

### 单入口测试 (jr_5175_verify.cjs, 经 5175 登录验证)
- **报告**: `artifacts/browser/jr_5175_verify_superadmin.log`
- 4 路由全部 PASS (根路径/岗位库/公司库/治理后台)
- Console 错误: 0 | 页面异常: 0
- 页面确认: 16,656 岗位 / 3,084 公司 / 9,771 canonical

### 69/69 三角色双端 QA (qa-3roles.mjs)
- **报告**: `artifacts/browser/qa-3roles/qa-3roles.json` + `qa-3roles-run.log`
- **TOTAL: 69/69 checks passed; passed=true**

| 角色 | desktop | mobile |
|------|---------|--------|
| normal | 10/10 ✓ | 13/13 ✓ |
| vip | 10/10 ✓ | 13/13 ✓ |
| superadmin | 10/10 ✓ | 13/13 ✓ |

- 搜索: 16,656 → 5,092 ✓
- 超管可达治理后台, 普通/VIP 被重定向 ✓
- no-leak: 全 clean ✓ | 关注/分页/筛选/详情导航全部通过 ✓

### API 补充验证 (38081)
- 登录 ok=True ✓ | 会话刷新 role=superadmin ✓
- 错误密码 HTTP 401 ✓ | 退出 ok=True ✓ | 退出后会话失效 ✓

## 9. QA 后核心表和公开 totals

| 指标 | 值 | 状态 |
|------|-----|------|
| jobs | 15397 | = 基线 ✓ |
| employer_entities | 9771 | = 基线 ✓ |
| fusion_canonical_jobs | 1861 | = 基线 ✓ |
| job_source_records | 17099 | = 基线 ✓ |
| canonical companies | 9771 | 黄金 ✓ |
| Hybrid total | 16656 | 黄金 ✓ |
| Beta public companies | 3084 | 黄金 ✓ |
| duplicate reduction | 245 | 黄金 ✓ |

> integration 测试产生的 `pgi_` 前缀测试数据已定向清理 (非 drop/truncate/rebuild), 4 核心表和公开 totals 全部恢复黄金值。

## 10. 当前 integration HEAD

```
5a4570a (HEAD -> hotfix/beta-readiness-integration)
test(pg-integration): set recruitment_regions on test company for beta public scope
```

## 11. 唯一预览地址

**http://127.0.0.1:5175/**

- backend = 38081
- PostgreSQL port = 55441
- database = jobradar_integration_v2_test
- jobs total = 16656
- Beta public companies = 3084
- canonical companies = 9771

---

## 环境关键信息

- **DATABASE_URL** 和 **TEST_POSTGRES_DATABASE_URL** 均指向 `postgresql://faymeg@127.0.0.1:55441/jobradar_integration_v2_test` (端口显式)
- **5432 同名误建库**: 暂时保留, 未执行 drop/rename/写操作
- **未合并 main, 未部署**, 5175 保持运行供最终验收
- **环境变量文件**: /private/tmp/jobradar-integration-runtime.env (mode 600, 含密钥, 不提交)
- **Python venv**: /Users/faymeg/.workbuddy/binaries/python/envs/default (psycopg 3.2.9)
