# JobRadar 生产 PostgreSQL 切换 · 最终交付报告

- **日期**：2026-07-27（切换窗口 04:30–05:11）
- **结论**：✅ **PRODUCTION_CUTOVER_COMPLETE** —— 生产已运行 PostgreSQL 黄金数据库 + 3b0a54b 修复代码，全部验收通过
- **代码基线**：`3b0a54b`（分支 `fix/pg-decimal-and-openings-index`，已推送 origin）
- **本轮不打正式 Tag**（按既定决策）

---

## 1. 执行摘要

生产站点 jobradar.rice.vin 已从 SQLite 单容器（临时回滚版 3d929c3）正式切换为 PostgreSQL 后端：

| 指标 | 切换前（回滚态） | 切换后 | 目标 | 判定 |
|---|---|---|---|---|
| 公司总数（/api/v2/companies total） | 947（旧生产曾为 0） | **9771** | 9771 | ✅ 精确命中 |
| 岗位总数（/api/v2/jobs hybrid total） | 1112 | **16656** | 16656 | ✅ 精确命中 |
| Decimal 序列化（openings/stats） | 500 报错 | **200 正常 JSON** | 修复 | ✅ |
| 登录 / 分页 / 岗位详情 / hybrid-read | — | 全部 200，分页无重叠 | — | ✅ |
| 移动端 UA（首页 / /jobs） | — | 200 / 302（未登录重定向，预期） | — | ✅ |
| 容器健康 | healthy | **healthy**（postgresql 后端） | — | ✅ |

**口径说明**：API hybrid total=16656 与 catalog_stats visibleRows=16901 是两个都正确的口径（后者为可见行、前者在其上叠加发布过滤）。16656 正是本次部署最初设定的验收目标值。

## 2. 数据路径（方案 A：黄金库提升）

1. **黄金基线构建（staging）**：307M 本地基线的 72 张内容表（官方迁移工具，DRYRUN→EXECUTE，逐表 source=target）+ 生产 PG 的 8 张用户/审计表（pg_dump --data-only --disable-triggers 叠加）。
2. **Parity 实证**：官方 `validate_database_backend.py` 同份 307M 数据分别跑 SQLite 与 PG，35 个计数字段全一致（mismatch_fields=0，PARITY_EXIT=0）。
3. **提升（X2b）**：`jobradar`（86M 错误数据）→ 改名 `jobradar_pre_cutover_86m` 保底；`jobradar_staging` → 改名 `jobradar` 上位。改名前双库 pg_dump -Fc 快照。
4. **关键计数（生产现库）**：jobs=15397、employer_entities=9771、fusion_canonical_jobs=1861、company_source_assets=9771、company_source_evidence=13497、job_source_records=17099、users=2、source_record_revisions=15461。

## 3. 代码变更（3b0a54b）

- **Decimal/datetime JSON 序列化修复**：`server._json_default`（Decimal→int/float、datetime→ISO、bytes→utf-8）接入唯一 JSON 出口 `_send_json` + 3 处审计日志。回归测试 `tests/test_json_decimal_serialization.py` PASS；生产端点 `/api/v2/admin/openings/stats` 由 500 → 200 实证。
- **v0008 索引剔除**：staging EXPLAIN (ANALYZE) 证明 planner 零采用该复合索引（收益来自既有 idx_openings_parent；瓶颈为 PL/pgSQL 分类器）。已从 `__init__.py`/`schema.sql`/迁移文件剔除，另立预计算跟进单 `reports/followup-opportunity-cte-precompute.md`。
- 部署包：`jr-prod-3b0a54b.tar.gz`（17,106,660 B），SHA256 完整值见 §6。仅同步 `app/` + `scripts/`，`deploy/`、`.env`、`data/`、`backups/` 全程未覆盖。

## 4. 事故复盘：v0001 checksum 漂移（切换中，已修复）

- **现象**：容器切换后崩溃循环 `migration 0001 checksum changed after application`，站点 502 约 15 分钟。
- **根因**：`v0001_initial.checksum()` 哈希的是 **schema.sql 的转换产物**而非迁移文件本身。3b0a54b 剔除 v0008 时删除了 schema.sql 中 3 行索引定义 → v0001 期望 checksum 变化 → 与库内账本（按旧 schema.sql 记录）不一致 → runner 拒启。v0001 文件内注释本有预警，提交时漏评估。
- **修复**：UPDATE `schema_migrations` 账本对齐 3b0a54b 期望 checksum（0001: `372c409b…` → `77200a63…`；0002–0007 本已一致）。纯账本操作，未动 schema 与数据。重启后 healthy。
- **预防规则（已入项目记忆）**：任何修改 schema.sql 的提交，切换前必须先在 staging 用目标 commit 代码跑 `manage_postgres_migrations.py status`，确认全部 APPLIED、无 CHECKSUM_MISMATCH。

## 5. 已知残留与待办

| 项 | 说明 | 优先级 |
|---|---|---|
| 分类器预计算 | `is_single_position` 等 PL/pgSQL 逐行调用是机会 CTE 主要成本（EXPLAIN 1908ms）。方案见 followup-opportunity-cte-precompute.md：预计算到列 + 回填迁移 + 重测 | 高 |
| 孤儿账本行/索引 | 生产 jobradar 库 schema_migrations 残留 0008 行 + `idx_openings_parent_review` 孤儿索引（无害，runner 不校验多余行），随预计算单一并清理 | 低 |
| 公司列表 `$` 占位名 | companies 首页排序出现 `$uuid` 形式公司名（job_count=0），疑为治理产物中的占位实体，建议排查来源或在 API 层过滤 | 中 |
| 旧库清理 | `jobradar_pre_cutover_86m`（122MB）建议保留 ≥2 周后评估删除 | 低 |
| 分支合并 | `fix/pg-decimal-and-openings-index` (3b0a54b) 待合入 main | 中 |
| jobListFirstPage 慢查询 | Phase 5 曾测 2300ms（缺 last_change_at 索引），与预计算单一并评估 | 中 |

## 6. 关键工件与回滚锚点

**SHA256**
- 部署包 `jr-prod-3b0a54b.tar.gz`：`1b643ad84b65caaaa1cecde94d16fb0f8478ba3ab7e0eaf9a30be8fcf83a6b3e`
- 307M 基线 SQLite：`c104b94f…`；生产 SQLite 快照（89,616,384 B）：`b1d4679e…`
- 回滚包 `jr-rollback-3d929c3.tar.gz`：`9fc9dbcc…b05d10`

**服务器备份（/opt/job-radar-beta/backups/）**
- `pre-cutover-promote-20260727T043922/`：切换前 compose(3593B)+.env(818B) + **双库 pg_dump**（jobradar_86m 12M / jobradar_staging_golden 41M，pg_restore -l 验证可读）
- `pre-rollback-20260727/`：3d929c3 回滚前的 app/ + compose + .env
- `pre-pg-cutover-20260727T003755/`：最初的 SQLite 一致快照 + 原始配置
- `deploy/.env.pre-cutover-bak`：切换前 .env（DATABASE_BACKEND=sqlite）

**回滚路径（如后续需要）**
1. 快速退 SQLite：`cp deploy/.env.pre-cutover-bak deploy/.env && docker compose up -d`（代码退 3d929c3 需再 rsync pre-rollback-20260727/app）。
2. 数据层反悔：两个 rename 反向执行即可恢复库名布局；或用 pg_dump 快照 pg_restore。

## 7. 迁移账本终态（生产 jobradar 库）

0001–0007 = 3b0a54b 期望 checksum（0001=`77200a63…`）；0008 为孤儿行（`307f2ca6…`），runner 不遍历、无影响。

---

*报告生成：WorkBuddy · 2026-07-27*
