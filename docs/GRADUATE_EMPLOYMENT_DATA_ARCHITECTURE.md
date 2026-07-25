# 毕业生就业数据自主化架构

## 核心边界

应届生与往届生是并列用户群。资格判断与背景匹配分离，来源同步与线上读取分离，来源记录与 canonical 岗位分离。

```mermaid
flowchart LR
  L["10 个旧表格"] --> R["来源记录与不可变版本"]
  O["官网 / ATS / 公共公告"] --> S["影子快照"]
  R --> J["jobs / job_openings"]
  S --> D["差异与异常保护"]
  J --> E["资格证据旁路层"]
  D --> M["用人单位 + 目标人群迁移状态"]
  M --> J
```

## 模型映射

- `employer_entities`：兼容原 company 的企业、事业单位、高校、医院、科研院所、学校和公共项目。
- `employer_aliases`：中文名、英文名、品牌名和来源名；不确定映射进入复核。
- `employer_merge_evidence`：自动合并证据、置信度、决定与审核人；不删除原记录。
- `company_source_registry`：继续作为调度事实源；`employer_source_registry` 是兼容视图。
- `employer_source_mappings`：一个来源覆盖多个单位，一个单位按不同目标人群关联多个来源。
- `recruitment_campaigns`、`recruitment_announcements`、`campaign_employers`、`campaign_jobs`：招聘批次、公告、参与单位和岗位。
- `jobs`：稳定 canonical 招聘记录；`canonical_jobs` 为兼容视图。
- `source_job_record_versions`、`spreadsheet_source_record_versions`：官方和表格来源的不可变记录。
- `job_graduate_eligibility`：应届、往届、应往届、在校、未知与成熟社招的证据层。
- `employer_audience_migrations`：最小切换单元为 `employer_id + audience_scope`。
- `audience_snapshot_counts`：每次影子快照分别统计应届、往届、两者和一般毕业生机会。

## 安全读取

当前线上读取不连接 `job_graduate_eligibility`，因此新分类不会隐藏、关闭或重排岗位。未来启用目标人群视图时：

1. `LEGACY_ONLY`、`SOURCE_DISCOVERY`、`SHADOW_SYNC`、`READY_TO_SWITCH` 仍读旧链路；
2. `OFFICIAL_PRIMARY` 只允许人工确认且 Feature Flag 开启；
3. 官方异常先读 last-known-good，再由对应目标人群的表格记录兜底；
4. 应届来源接管不改变往届迁移状态，反之亦然；
5. 未知资格可以参与“资格待确认”，不能批量隐藏。

## 推荐接口

推荐分解为 `eligibility_score`、`background_match_score`、`skill_match_score`、`career_direction_score`、`location_match_score`、`application_urgency_score`。先用用户毕业年份、毕业状态、工作经历和公告原文判断资格，再排序；应届或往届标签本身不提供额外权重。
