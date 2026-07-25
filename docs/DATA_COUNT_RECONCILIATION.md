# 数据数量口径核对

本报告对应 `reports/job_visibility_reconciliation.csv`，由 `python3 app/job_radar.py beta-audit` 只读生成。它不改写 `jobs`、`job_openings`、`job_source_records` 或用户关系。

| 数据层 | 当前数量 | 解释 |
|---|---:|---|
| `jobs` | 15,397 | 生产岗位实体和既有主键 |
| `job_openings` | 16,662 | 14,122 条已结构化/核验拆分岗位，加上待处理父记录 |
| `job_source_records` | 17,099 | 来源证据记录；同一岗位可以有多个来源 |
| 当前机会查询 `visibleRows` | 16,901 | 2,719 个直接岗位 + 14,122 个拆分岗位 + 60 个明确岗位范围记录 |
| 当前有效机会查询 `activeVisibleRows` | 16,891 | 在可见口径上排除已确认关闭或过期的记录 |
| `fusion_canonical_jobs` | 1,861 | 旁路融合资产，不替换生产主键 |
| 融合试运行岗位 | 2,437 | 首批试运行输入范围，不是全库岗位数 |
| 融合试运行来源记录 | 2,549 | 首批试运行来源范围，不是全库来源数 |

此前页面出现的 16,841 是旧页面/旧筛选快照，不再由当前 `search_job_opportunities` 查询生成。当前统一口径以 `get_job_catalog_stats()` 和本报告生成时间为准。

本次审计结果为 17,099/17,099 条来源记录具备 `current_job_id` 或 canonical 关联，`active_source_coverage_rate=100%`。其中 5,964 条来源记录透传为 legacy 可见行，128 条同时有确认的 canonical 资产，10,792 条处于治理/拆分审计状态，215 条有 canonical 资产但当前父记录仍需继续审计。未展示记录均进入 `missing_visible_jobs.csv`，原因包括岗位拆分缺失、可能重复、链接缺失和确认关闭；没有来源记录被静默删除。

质量不完整、资格未知和可能重复记录继续保留。质量只影响排序和补全队列，不作为删除条件；可能重复在人工审核前不强制合并。
