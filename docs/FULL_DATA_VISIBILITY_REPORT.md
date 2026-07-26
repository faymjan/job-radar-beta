# JobRadar 岗位与用人单位完整可见性报告

验收日期：2026-07-26  
验收范围：本地代码、只读生产一致性快照、迁移后的本地 PostgreSQL 快照、真实桌面/移动浏览器。未连接生产服务器，未修改生产数据库，未部署，未执行 Git commit/push。

## 最终结论

`FULL_DATA_VISIBILITY_READY_WITH_LIMITATIONS`

岗位与公司读取链路已经在 SQLite 和 PostgreSQL 上闭合，普通用户 API 与真实浏览器显示相同 total。剩余限制不是数据库可见性丢失：一是部分既有 canonical 用人单位名称包含前导符号、UUID 或行业文本，需要后续实体质量治理；二是 PostgreSQL migration `0007` 依赖目标 PostgreSQL 16 提供 ICU；三是本轮按约束未验证生产容器挂载、生产 Feature Flag 或线上缓存。

## 根因与修复

### 公司只显示部分

修复前公司 API 从当前岗位集合反向聚合，并要求存在当前有效岗位。它没有从 `employer_entities` 主表出发，导致 6,667 个当前无有效岗位的 canonical 主体消失；原始公司名与 `company_key` 混合分组还把 3,104 个主体拆成 3,121 个列表组。

修复后公司 API 从全部 `ACTIVE + MAPPED` 的 `employer_entities` 出发，LEFT JOIN 同一 Hybrid opportunity 集合的岗位聚合。默认 `status=all`，0 岗位公司返回 `active_job_count=0`，详情页返回 200 并显示“暂无在招岗位”。

```text
修复前默认公司 API total: 3,121
修复后默认公司 API total: 9,771
最终有效 canonical 公司: 9,771
差额: 0
```

### 岗位只显示部分

本地真实快照没有固定 1,000/3,000 条岗位上限。修复前普通用户岗位 API 返回 16,901 条 legacy opportunity，但：

- Hybrid 只覆盖字段，不按确认 canonical 证据去重；
- 普通用户即使开 flag 仍受测试邮箱白名单限制；
- 前端标题用 `directJobs + splitJobs`，少报 60 条待细分但可浏览记录；
- 岗位、公司列表和公司详情没有共用同一 Hybrid 基础集合；
- 生产环境约 1,000 条的现象仍只能由实际数据库挂载、Feature Flag、旧 bundle 或运行时缓存解释，不能归因于 SQLite/PostgreSQL。

修复后普通用户在 `ENABLE_HYBRID_JOB_READ=1` 时与管理员使用相同 Hybrid 集合。只对 `EXACT_MATCH/HIGH_CONFIDENCE` 去重，`POSSIBLE_MATCH` 保持分别显示。前端直接显示 API `total`。

```text
修复前 legacy API total: 16,901
修复后 Hybrid API total: 16,656
确认重复减少: 245
当前有效: 16,646
历史/明确关闭: 10
```

## 9,771 的准确口径

`9,771` 已经是最终有效 canonical 用人单位主体，不是仍需扣减的原始实体数：

```text
9,771 employer_entities
- 0 别名实体（别名单独存于 employer_aliases）
- 0 已合并源实体
- 0 禁用实体
- 0 删除实体
= 9,771 ACTIVE + MAPPED canonical employers
```

其中 3,107 家有 Hybrid 可见岗位，3,104 家有当前有效岗位，6,667 家暂无在招，6,664 家没有任何 Hybrid 可见岗位。

## 完整数据总账

SQLite 与 PostgreSQL 结果完全一致：

| 指标 | 数量 |
| --- | ---: |
| 来源记录 | 17,099 |
| raw 原始资产 | 17,099 |
| 生产岗位 | 15,397 |
| 拆分岗位记录 | 16,662 |
| fusion canonical 岗位 | 1,861 |
| legacy 可见机会 | 16,901 |
| Hybrid 可见机会 | 16,656 |
| 当前有效 Hybrid 机会 | 16,646 |
| canonical 标识展示行 | 467 |
| legacy 透传展示行 | 16,189 |
| 确认重复减少 | 245 |
| POSSIBLE_MATCH | 229 |
| 信息待补充 | 15,093 |
| 资格待确认 | 1,203 |
| 状态待确认 | 2,943 |
| 历史/明确关闭 | 10 |
| 最终 canonical 公司 | 9,771 |
| 有可见岗位公司 | 3,107 |
| 有有效岗位公司 | 3,104 |
| 暂无在招公司 | 6,667 |
| 无任何可见岗位公司 | 6,664 |

岗位 reason ledger：

| 分类 | 数量 |
| --- | ---: |
| 当前有效显示 | 16,646 |
| 历史/明确关闭显示 | 10 |
| `SPLIT_INTO_OPENINGS` | 2,727 |
| `MIGRATION_STATE_HIDDEN` | 0 |
| `NOT_A_SINGLE_JOB` | 9,891 |
| `POSSIBLE_SPLIT_PENDING_REVIEW` | 2,540 |
| `DUPLICATE_CONFIRMED` | 245 |
| 合计 | 32,059 |
| 数据库岗位/拆分相关记录 | 32,059 |
| 差额 | 0 |

## 992 条失活审计

| 分类 | 数量 | 处理 |
| --- | ---: | --- |
| 已明确结束 | 31 | 保留历史状态，不删除 |
| 仍在其他来源存在 | 169 | 不作为全局关闭依据 |
| 来源不完整，不能判定 | 792 | 不推进缺失次数，保留 last known good |
| 合计 | 992 | 可由 CSV 重现 |

来源分布：`fs24=493`、`xiaolin=445`、`td1=35`、`td4=19`；覆盖 971 个岗位和 836 家公司。四个来源都需要登录或验证码，旧 `status=ok` 快照缺少完整性、授权、schema、行数与 absence semantics 证据，不能安全失活。

现行规则要求：`FULL_SNAPSHOT + complete_success + is_complete + schema_parse_success + row_count_valid + authorization_valid + 服务端 allow-list`。空表、异常骤降、登录/验证码失败、部分加载和解析失败均不推进缺失；重复 snapshot ID 幂等；重新出现会在同一事务恢复 active 并清零 streak。

## 静默过滤与硬上限

保留的合理边界：

- 有 accepted child opening 的父记录不重复展示，reason 为 `SPLIT_INTO_OPENINGS`。
- 无法识别为具体岗位或明确岗位范围的根记录不混入岗位库，reason 为 `NOT_A_SINGLE_JOB`。
- candidate/空岗位名 opening 不自动发布，reason 为 `POSSIBLE_SPLIT_PENDING_REVIEW`。
- `EXACT_MATCH/HIGH_CONFIDENCE` 的非代表成员不重复展示，reason 为 `DUPLICATE_CONFIRMED`。
- `EXPIRED/OFFICIAL_CLOSED` 保留为历史，不物理删除。

已移除或修正的静默过滤：

- 公司列表不再要求岗位存在；
- 公司详情不再因 0 active job 返回 404；
- 普通用户 Hybrid 不再依赖测试邮箱白名单；
- 信息缺失、资格未知、状态未知不参与 WHERE 排除；
- 岗位与公司 total 均在 LIMIT/OFFSET 前计算；
- 前端不再用当前页长度或 `direct + split` 代替 API total。

硬编码限制：

- 岗位/公司单页最大 50 条，仅限制单请求，不限制 total；
- 普通用户 15 分钟 24 个不同岗位页的反批量浏览保护仍保留，不影响直接访问第 1,000 条后的单页验收，但会限制短时间连续遍历全部 417 个 Hybrid 页；
- 岗位和公司默认列表不存在固定 `LIMIT 1000` 或 `LIMIT 3000`；
- 代码库内其他 `LIMIT 300/1000` 属于精选、来源批处理或 ATS 拉取，不是普通岗位/公司 catalog total。

## Hybrid 实际使用

- 岗位列表：`_opportunity_cte(hybrid=True)`。
- 公司列表：从 `employer_entities` LEFT JOIN 同一 Hybrid opportunity 聚合。
- 公司详情：同一 Hybrid opportunity，默认只列当前有效/状态待确认岗位。
- 岗位详情：保留 legacy `job_id`，再覆盖确认 canonical 字段，收藏、投递和历史关系不变。
- 统计与 reason ledger：同一 `_opportunity_cte`。
- `ENABLE_HYBRID_JOB_READ=0`：立即回退 legacy opportunity。
- `OFFICIAL_PRIMARY=0`：保持不变。

## 代码与接口

主要修改：

- `app/store.py`
- `app/hybrid_jobs.py`
- `app/server.py`
- `app/config.py`
- `app/tasks.py`
- `frontend/src/features/companies/CompaniesPage.vue`
- `frontend/src/features/companies/CompanyDetailPage.vue`
- `frontend/src/features/jobs/JobsPage.vue`
- `frontend/src/features/jobs/JobBrowseList.vue`
- `frontend/src/features/jobs/JobCard.vue`
- `frontend/src/features/jobs/JobDetailPanel.vue`
- `frontend/src/features/jobs/JobList.vue`
- `frontend/src/features/jobs/Pagination.vue`
- `frontend/src/features/jobs/JobVisibilityBadges.vue`
- `frontend/src/types/index.ts`
- `tests/test_visibility_rules.py`
- `tests/test_postgresql_snapshot_api.py`
- `tests/test_postgresql_integration.py`

新增 PostgreSQL migration：`0007 company_key_unicode_parity`。没有新增 SQLite migration 或破坏性 schema 变更；occurrence 安全状态复用既有 `source_job_absence_streaks`。

新增普通用户岗位字段：`needs_information`、`qualification_status`、`qualification_unknown`、`status_unknown`。公司响应新增/明确：`active_job_count`、`visible_job_count`、`historical_job_count`、`summary`、`hybridRead`。岗位响应新增/明确：`catalogStats`、`visibilityLedger`、`hybridRead`。

## 验证结果

- Python compile：PASS。
- SQLite 完整 acceptance：PASS。
- SQLite 可见性、岗位机会、数据融合、资格、来源迁移/编排、同步安全、双客户端：PASS。
- PostgreSQL migration 0001–0007、集成、并发、事务回滚：PASS。
- PostgreSQL 迁移快照普通用户 HTTP：PASS，岗位 16,656，公司 9,771。
- Reconcile 真实快照三次：`2,589 / 0 / 0` 新增，第二、三次业务变更和 occurrence 增量均为 0。
- Frontend typecheck：PASS。
- Frontend Vitest：56/56 PASS。
- Frontend production build：PASS。
- 桌面真实浏览器：PASS，无横向溢出。
- 390×844 移动真实浏览器：PASS，第一条岗位首屏可见，筛选/详情无横向溢出。

## 已知限制与交接

1. 部分既有 canonical_name 明显是带前导标记、UUID 或行业文本的低质量主体。它们属于实体数据质量债务，不应在本轮通过静默隐藏来减少 9,771。
2. PostgreSQL migration `0007` 使用 ICU collation；目标 PostgreSQL 16 必须在 WorkBuddy 部署前执行 migration status 和 company-key parity 检查。
3. 本轮未连接生产环境，因此线上约 1,000 条现象仍需 WorkBuddy 在部署时核对实际数据库文件/volume、`ENABLE_HYBRID_JOB_READ=1`、新静态 bundle 和缓存失效。
4. Hybrid CTE 在本地真实快照上加载约需数秒；它是正确性优先的读取模型。后续可独立评估物化读取层，但不应在本轮增加数据库复杂度。

当前代码已达到可交给 WorkBuddy 做 Git checkpoint 的状态。建议交给 WorkBuddy 部署前先执行：完整备份、migration 0007/ICU 检查、环境变量与挂载核对、SQLite/PostgreSQL 二选一的同口径 smoke test，再按 Feature Flag 开启普通用户 Hybrid Read。
