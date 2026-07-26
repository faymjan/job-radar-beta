# JobRadar 数据可见性总账审计

审计日期：2026-07-26  
审计对象：`/private/tmp/jobradar-production-snapshot-20260726.sqlite3`（只读生产一致性快照）  
审计阶段：修复前基线 + 修复后 SQLite/PostgreSQL 与真实浏览器验收。

## 结论摘要

1. `16,901` 来自 `app/store.py:get_job_catalog_stats()` 的明确等式：
   `2,719 直接单岗位 + 14,122 已接受拆分岗位 + 60 待继续细分的明确岗位范围 = 16,901`。
2. 修复前无筛选普通岗位查询 `search_job_opportunities({}, 1, 40)` 的 `total` 为 `16,901`，最后一页为第 `423` 页、`21` 条。SQL 没有 1,000 或 3,000 条总量上限。
3. 修复前岗位页列表没有再次过滤 API items，但页面主标题使用 `directJobs + splitJobs = 16,841`，少报了仍可浏览的 `60` 条待细分记录；分页组件使用的仍是 API 真值 `16,901`。
4. `9,771` 已经是最终有效 canonical 用人单位主体数，不是待扣减的原始实体数。`employer_entities` 中 9,771 行全部为 `ACTIVE + MAPPED`，主键、canonical 名称均唯一，且全部满足 `employer_id = company_key(canonical_name)`。
5. 修复前公司 API 不是从 `employer_entities` 出发，而是从当前有可见在招岗位的 `company_jobs` 反向聚合。修复前 API `total=3,121`，其中只有 `3,104` 个唯一 `company_key`，同一主体因原始名称不同产生 17 个重复分组。
6. 因此公司默认 total 的真实差额为：`9,771 - 3,121 = 6,650`；按唯一主体比较则为 `9,771 - 3,104 = 6,667`。前一个数是用户当前看到的 total 差，后一个数是缺失 canonical 主体数。
7. 修复前 Hybrid Read 只是对 legacy 查询结果做字段覆盖，不会加入 canonical-only 行，也没有执行确认重复去重。当前快照 1,861 个 fusion canonical 均有有效 `production_job_id`；确认匹配覆盖 265 个 production job，实际可见列表中覆盖 287 行、113 个 canonical ID，剩余 16,614 行为 legacy passthrough，总数仍为 16,901。
8. 确认匹配证据可识别 348 个非主 production legacy job；其中 176 个根岗位贡献 425 个当前可见行。它们是后续 Hybrid Read 可审计去重对象。229 条 `POSSIBLE_MATCH` 不在此集合，必须继续分别展示。

## 修复后闭环

同一份 2026-07-26 一致性快照分别由 SQLite 与迁移后的 PostgreSQL 运行完全相同的应用读取函数，结果逐项一致：

| 指标 | SQLite | PostgreSQL | 差额 |
| --- | ---: | ---: | ---: |
| 生产岗位 | 15,397 | 15,397 | 0 |
| 拆分岗位记录 | 16,662 | 16,662 | 0 |
| 来源记录 | 17,099 | 17,099 | 0 |
| raw 原始资产 | 17,099 | 17,099 | 0 |
| legacy 可见机会 | 16,901 | 16,901 | 0 |
| Hybrid 可见机会 | 16,656 | 16,656 | 0 |
| 当前有效 Hybrid 机会 | 16,646 | 16,646 | 0 |
| 确认重复减少 | 245 | 245 | 0 |
| 带 canonical 展示标识的行 | 467 | 467 | 0 |
| legacy 透传展示行 | 16,189 | 16,189 | 0 |
| 历史/明确关闭展示行 | 10 | 10 | 0 |
| 信息待补充 | 15,093 | 15,093 | 0 |
| 资格待确认 | 1,203 | 1,203 | 0 |
| 状态待确认 | 2,943 | 2,943 | 0 |
| POSSIBLE_MATCH | 229 | 229 | 0 |
| 最终有效 canonical 用人单位 | 9,771 | 9,771 | 0 |
| 有 Hybrid 可见岗位的单位 | 3,107 | 3,107 | 0 |
| 有当前有效岗位的单位 | 3,104 | 3,104 | 0 |
| 暂无在招岗位的单位 | 6,667 | 6,667 | 0 |
| 完全无可见岗位的单位 | 6,664 | 6,664 | 0 |

修复后的岗位总账为：

```text
32,059 数据库岗位/拆分相关记录
= 16,646 当前有效显示
+ 10 历史或明确关闭显示
+ 2,727 SPLIT_INTO_OPENINGS
+ 0 MIGRATION_STATE_HIDDEN
+ 9,891 NOT_A_SINGLE_JOB
+ 2,540 POSSIBLE_SPLIT_PENDING_REVIEW
+ 245 DUPLICATE_CONFIRMED
```

`gap=0`。信息缺失、资格未知和状态未知只形成提示与排序信号，不属于排除 reason。`POSSIBLE_MATCH` 不计入 `DUPLICATE_CONFIRMED`。

修复后的 API 与浏览器结果：

| 检查 | 结果 |
| --- | --- |
| 普通用户岗位 API 无筛选 total | 16,656 |
| 岗位 API 第 1,000 条后分页 | PASS；专项测试 page 26 |
| 普通用户公司 API 默认 total | 9,771 |
| 当前有在招筛选 | 3,104 |
| 暂无在招筛选 | 6,667 |
| 公司第 3,000 家后分页 | PASS；浏览器第 76 页显示 3,001–3,040 |
| 0 岗位公司详情 | PASS；返回 200 和“暂无在招岗位” |
| 桌面端页面横向溢出 | 无 |
| 390×844 移动端横向溢出 | 无 |
| 移动端岗位首屏 | 第一条岗位可见 |
| 移动端筛选与详情 | 不遮挡，不需要横向滚动 |

修复后的共同读取路径为 `app/store.py:_opportunity_cte(hybrid=True)`：岗位列表、公司列表、公司详情和统计接口均从该集合派生。普通用户与管理员由同一个 `ENABLE_HYBRID_JOB_READ` 部署开关控制；关闭后仍可立即回到 legacy opportunity 读取。`OFFICIAL_PRIMARY=0` 的语义未改变。

PostgreSQL migration `0007` 修复 `company_key()` 的 Unicode 小写与 Python/SQLite 标识规则差异；否则 PostgreSQL 会少映射 5 家公司。迁移使用 ICU collation，目标 PostgreSQL 16 环境必须确认包含 ICU 支持。

## 岗位可见性漏斗

| 层级 | 修复前数量 | 实际表/查询 | 说明 |
| --- | ---: | --- | --- |
| 来源记录总数 | 17,099 | `job_source_records` | 生产来源记录，一条记录可与其他来源指向同一岗位 |
| 有效来源记录数 | 17,098 | `job_source_occurrences WHERE active=1` | 当前表没有独立 source-record status，使用 active occurrence 作为有效口径；另 1 条 inactive |
| 原始资产记录数 | 17,099 | `raw_job_source_record` | 与来源记录逐条保留 |
| 拆分岗位记录数 | 16,662 | `job_openings` | 14,122 条 structured/verified；2,540 条 candidate |
| 生产岗位数 | 15,397 | `jobs` | legacy 生产根记录，主键和用户关系载体 |
| legacy 岗位数 | 15,397 根记录 | `jobs` | 展示层会把被接受拆分的父记录替换为子岗位，不能直接当作页面行数 |
| fusion canonical 岗位数 | 1,861 | `fusion_canonical_jobs` | 旁路融合资产；全部有 production job 映射 |
| 修复前 Hybrid Read 总数 | 16,901 | `search_job_opportunities` + overlay | 当前 Hybrid 不改变集合，只覆盖部分字段 |
| 普通用户允许展示岗位数 | 16,901 | `/api/v2/jobs` 无筛选 | 包含 10 条 expired/official-closed 历史行，排序靠后而非静默删除 |
| 当前有效可见岗位数 | 16,891 | 同一 opportunity 口径排除 `EXPIRED/OFFICIAL_CLOSED` | `UNKNOWN` 仍算可能有效，不被隐藏 |
| API 无筛选 total | 16,901 | `search_job_opportunities({}, page, page_size)` | count 在 LIMIT/OFFSET 前执行 |
| API 默认筛选后 total | 16,901 | 前端默认只发送 `sort=complete, scope=opportunities` | `sort` 只排序，不过滤 |
| 前端标题 total | 16,841 | `JobsPage.vue` 的 `directJobs + splitJobs` | 错误少报 60 条 pending split；分页 total 仍为 16,901 |
| 最大页码 | 423 | page size 40 | 最后一页 21 条 |

生产根记录到可见行的闭合等式：

```text
15,397 生产根记录
- 2,727 已被 accepted child openings 替代的父记录
- 9,891 不能识别为具体单岗位或明确岗位范围的治理记录
= 2,779 直接展示根记录

2,779
= 2,719 直接单岗位 + 60 明确范围待细分记录

2,779 + 14,122 accepted child openings = 16,901
```

完整记录层还包含 2,540 条 candidate opening。它们是拆分审核候选，不是已经确认的岗位，不应与 `POSSIBLE_MATCH` 混淆，也不能靠放宽条件直接进入前台。

### 字段完整性和待确认状态

对 16,901 条无筛选 opportunity 行的修复前统计：

| 状态 | 数量 | 当前行为 |
| --- | ---: | --- |
| 缺申请链接 | 217 | 仍返回 |
| 缺 JD/requirements | 15,237 | 仍返回 |
| 缺地点 | 16 | 仍返回 |
| 截止状态 UNKNOWN | 3,045 | 仍返回 |
| `information_status=partially_public` | 16,841 | 仍返回，但前端尚无统一“信息待补充”标签 |
| 待细分明确范围 | 60 | 仍返回 |
| 资格 `UNCERTAIN` | 1,366 个生产根岗位 | 不被岗位 SQL 排除，但普通用户 API 未附加明确资格状态字段/标签 |

因此，“信息不完整或资格未知导致 16,901 减少”不是当前岗位 SQL 的根因；问题是前端口径少报、Hybrid 未真正去重，以及服务器运行时配置/数据库挂载需要单独验收。

## 用人单位可见性漏斗

| 层级 | 数量 | 说明 |
| --- | ---: | --- |
| 用人单位实体总数 | 9,771 | `employer_entities` |
| canonical 主体数 | 9,771 | employer_id 与 canonical_name 均唯一 |
| 别名记录数 | 9,771 | `employer_aliases`，全部指向上述主体；不是额外独立实体 |
| 别名实体数 | 0 | 当前 schema 不把 alias 存成 employer entity |
| 已合并源实体数 | 0 | `employer_merge_evidence` 无已决合并记录，主体表无 merged 状态 |
| 禁用实体数 | 0 | 全部 `employer_status=ACTIVE` |
| 删除实体数 | 0 | 无 deleted 状态/软删除行 |
| 最终有效 canonical 主体 | 9,771 | 默认公司 API 应返回的 total |
| 至少有来源岗位记录的主体 | 8,641 | `job_source_records` 按 company_key 映射 |
| 至少有来源记录或 company lead | 9,771 | 8,641 岗位来源主体与 2,153 lead 主体的并集 |
| 至少有 legacy 根岗位的主体 | 8,641 | `jobs` 按 company_key 映射 |
| 至少有 fusion canonical 岗位的主体 | 100 | 当前 100 家试运行范围 |
| 至少有 Hybrid 可见岗位的主体 | 3,107 | 修复后的 16,656 条 Hybrid 行中排除“企业未公开”占位键后 |
| 当前有有效在招岗位的主体 | 3,104 | 排除 10 条历史行后；另 1 条 active 行没有可映射公司 |
| 当前无有效在招岗位的主体 | 6,667 | `9,771 - 3,104` |
| 完全无 Hybrid 岗位的主体 | 6,664 | `9,771 - 3,107`，这些主体仍有来源/lead 证据 |
| 公司 API 无筛选 total | 3,121 | raw name + company_key 双重分组导致 17 个重复组 |
| 前端显示 total | 3,121 | 直接显示后端 total，并错误称为“在招公司” |

`9,771` 的准确等式是：

```text
9,771 employer_entities
- 0 别名实体（别名只在 employer_aliases）
- 0 已合并源实体
- 0 禁用实体
- 0 删除实体
= 9,771 最终有效 canonical 公司
```

## Hybrid Job Read 专项结论

| 检查项 | 修复前结果 | 代码位置 |
| --- | --- | --- |
| 岗位 API 是否使用 Hybrid | 条件使用 | `app/server.py:697-706` |
| 普通用户是否只由 flag 控制 | 否；还必须在邮箱白名单 | `app/hybrid_jobs.py:20-27` |
| 是否 canonical + legacy UNION | 否；先跑 legacy query，再 overlay | `app/hybrid_jobs.py:105-109` |
| canonical-only 是否可加入 | 否 | 当前 1,861 条均有 production 映射，因此快照暂未产生丢行 |
| confirmed duplicate 是否去重 | 否；comparison 固定报告 reduction=0 | `app/hybrid_jobs.py:112-132` |
| POSSIBLE_MATCH 是否保持分别展示 | 是 | 只有 EXACT/HIGH_CONFIDENCE 被认为 confirmed |
| 公司列表是否使用 Hybrid | 否 | `app/store.py:4501-4528` 自建 active-only CTE |
| 公司详情是否使用 Hybrid | 否 | `app/store.py:4740-4742` 直接调用 legacy opportunity query |
| 公司列表/详情口径是否一致 | 否 | 列表使用 `_company_catalog_cte`，详情另加 deadline filter |
| SQLite/PostgreSQL flag 解析 | 一致 | `app/config.py:79-84`，严格解析字符串 `"1"` |
| `OFFICIAL_PRIMARY=0` 语义 | 保持 | `ENABLE_OFFICIAL_PRIMARY_SWITCH` 默认严格为 false |

## 静默过滤与上限清单

| 文件/行 | 条件 | 修复前影响 | 判断 |
| --- | --- | ---: | --- |
| `app/store.py:4179-4184` | 父记录存在 structured/verified child 时排除父记录 | 2,727 父记录；由 14,122 子岗位替代 | 合理，但需要 reason `SPLIT_INTO_OPENINGS` |
| `app/store.py:4185-4195` | 未切换来源 migration baseline 排除 | 当前 0 | 合理的来源切换保护 |
| `app/store.py:4196-4198` | 只接受单岗位、已核验单岗位或明确多岗位范围 | 9,891 根记录 | 合理，但必须账本化为 `NOT_A_SINGLE_JOB`，不能模糊写 quality issue |
| `app/store.py:4224-4225` | 只接受 structured/verified 且岗位名非空的 opening | 2,540 candidate opening 未展示 | 合理，reason 为 `POSSIBLE_SPLIT_PENDING_REVIEW` |
| `app/store.py:4229-4230` | 排除 unpublished/空岗位名 | accepted opening 影响 0；对治理记录是最终边界 | 合理 |
| `app/store.py:4516` | 公司聚合要求 company 非空 | 1 条 active opportunity 使用“企业未公开”占位，无法映射实体 | 合理，但需 reason `EMPLOYER_MAPPING_MISSING` |
| `app/store.py:4517,4527` | 公司聚合排除 expired/official closed | 10 个历史 opportunity 行 | 岗位计数合理；不能因此删除公司主体 |
| `app/store.py:4661-4700` | 公司列表从 job CTE 出发并 INNER 聚合 | 缺 6,667 个无 active job 主体；另有 17 个重复名称组 | 必须修复为 employer_entities LEFT JOIN |
| `app/store.py:4720-4733` | 公司详情找不到 active job 就返回 None | 所有无 active job 公司均被误报“不存在” | 必须修复 |
| `app/store.py:4740-4742` | 公司详情硬编码 active deadline 状态 | 历史岗位不在详情默认列表 | 可以作为 active 口径，但需返回历史统计和合理空状态 |
| `app/hybrid_jobs.py:22-27` | flag 开启后普通用户仍需邮箱白名单 | 非白名单普通用户完全不走 Hybrid | 与本轮普通用户一致性目标冲突 |
| `app/server.py:668`、`app/config.py:307` | 单页最大 50 | 不影响 total | 合理的单请求容量限制 |
| `app/store.py:1149-1186` | 免费用户 15 分钟最多 24 个不同岗位页 | 前端每页 40 时最多连续访问 960 条；最大 50 时 1,200 条 | 安全策略合理但与“可访问全部页”验收冲突，需要按安全边界专项调整/测试 |
| `frontend/src/features/jobs/JobsPage.vue:88,186` | 标题用 direct+split，不含 pending split | 少报 60，显示 16,841 而非 16,901 | 必须改用 API total |
| `frontend/src/features/companies/CompaniesPage.vue:14-17` | 无公司状态筛选，默认 jobs 排序 | 用户无法查看无岗位公司 | 必须新增 all/active/inactive/watched |
| `frontend/src/features/companies/CompaniesPage.vue:40,56-87` | 全部文案假设“在招公司” | 0 岗位公司没有展示语义 | 必须修复 |

### 硬编码上限结论

- 岗位和公司默认列表查询中没有固定 `LIMIT 1000` 或 `LIMIT 3000`。
- `ABUSE_PAGE_SIZE=50` 是单页上限，不是总量上限。
- `job_browse_allowed` 的 24/48 个不同页窗口是实际遍历限制，会阻止普通用户在 15 分钟内连续访问全部 423 页。
- 代码库其他 `LIMIT 300`、`LIMIT 1000` 位于精选、来源迁移批处理或 ATS 拉取，不是岗位库/公司库 total 截断。

## 修复边界

后续修改必须：

1. 从 9,771 个有效 `employer_entities` 出发构建公司列表，岗位聚合只能 LEFT JOIN。
2. 建立岗位、公司列表、公司详情共用的 Hybrid 基础集合；只对 `EXACT_MATCH/HIGH_CONFIDENCE` 执行有证据的去重，保留 229 条 `POSSIBLE_MATCH`。
3. 为未展示的父记录、候选拆分、确认重复、历史关闭和无公司映射建立明确 reason code，总账差额为 0。
4. 保留 legacy IDs 和用户收藏、投递、历史关系；canonical 只改变读取展示，不覆盖 `VERIFIED_MANUAL`。
5. 修复后用同一快照分别在 SQLite 和 PostgreSQL 执行相同 total、分页、详情和总账断言。
