# 992 条 occurrence 失活审计

审计日期：2026-07-26  
审计对象：真实 reconcile 快照保留库与 `reports/occurrence_deactivation_992.csv`。

## 结果

| 分类 | 数量 | 结论 |
| --- | ---: | --- |
| 已明确结束 | 31 | 来源记录本身带有结束事实，可保留历史状态 |
| 仍在其他来源存在 | 169 | 不应作为全局岗位关闭依据，仍由其他来源代表 |
| 来源不完整，不能判定 | 792 | 本次不推进缺失计数，保留 last known good |
| 合计 | 992 | 与第三轮审计导出的 occurrence 数一致 |

来源分布为 `fs24=493`、`xiaolin=445`、`td1=35`、`td4=19`。覆盖 `971` 个岗位、`836` 个用人单位；没有证据表明 canonical 重定向导致这批记录失活。

## 根因

四个来源均需要登录或验证码。历史快照只写入 `status=ok`，没有证明完整读取、授权仍有效、schema 解析成功、行数合理或“缺失代表下线”的来源语义，因此旧 finalizer 把不完整读取当作完整快照处理。该判断不安全，已改为服务器侧门控。

## 现行安全规则

`app/tasks.py:source_snapshot_absence_eligibility()` 只有在以下条件全部满足时才允许推进连续缺失：`FULL_SNAPSHOT`、`complete_success`、`is_complete=true`、`schema_parse_success=true`、`row_count_valid=true`、登录来源授权有效、来源在 `JOBRADAR_SOURCE_ABSENCE_MEANS_INACTIVE` 服务端 allow-list 中。空快照、骤降、解析失败、授权失败和部分结果进入隔离状态，不改变 occurrence active 状态。

缺失需通过连续完整健康快照（默认 3 次）才会把 `job_source_occurrences.active` 置为 0；记录永不删除。重复使用同一 `snapshot_id` 不会重复增加 streak；重新出现会清零 streak 并恢复 active。

## 可复核证据

逐条记录、来源状态、缺失次数、其他来源存在性、明确结束标记和分类原因见 [occurrence_deactivation_992.csv](/Users/faymeg/Projects/job-radar-beta/reports/occurrence_deactivation_992.csv)。
