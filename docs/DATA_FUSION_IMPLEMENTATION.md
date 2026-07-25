# 多来源岗位数据融合与岗位资产化第一阶段

## 结果摘要

本阶段在现有生产链路旁路建立岗位资产层。原有 `jobs`、`job_source_records`、用户关系和表格导入任务没有被替换或清理。

本次实跑基线：

- 生产岗位：15,397 条，运行前后数量不变。
- 来源岗位记录：17,099 条，全部进入 `raw_job_source_record`。
- 来源批次：16 个已识别批次。配置中的 10 个文档来源仍保持原有导入入口；当前数据库中已有记录的文档来源为 `td1`、`td4`、`fs24`、`xiaolin`、`wps_foreign_june`、`wps_foreign_july`，其余来源没有伪造数据。
- 用人单位实体：9,771 个，原名称没有删除。
- 试运行范围：按来源岗位数选择 100 家用人单位、2,437 个生产岗位、2,549 条来源记录。
- 旁路 canonical 岗位：1,861 条；其中 A 级 1,328 条、B 级 120 条、C 级 413 条。
- 可能匹配待审核：229 条。没有把可能匹配强制合并到生产岗位。
- 字段补全审计：1,853 条。每条记录保留字段、旧值、新值、来源和置信度。

## 数据链路

```text
job_source_records + jobs
        |
        v
raw_job_source_record (不可变原始仓库)
        |
        +--> source_import_batch (批次账本)
        |
        v
employer_entity_mapping (公司规范化证据)
        |
        v
fusion_source_job_record (来源岗位记录)
        |
        +--> job_match_confidence (跨来源匹配证据)
        +--> job_field_enrichment (字段补全审计)
        +--> job_quality_scores (质量评分)
        |
        v
fusion_canonical_jobs (旁路 canonical 岗位资产)
```

`canonical_jobs` 兼容视图仍指向现有生产 `jobs`；融合表使用 `fusion_` 前缀，避免误读和误写生产实体。

## 新增数据库对象

全部为 additive migration：

- `raw_job_source_record`：保留来源、批次、文件、表名、行号、原始字段、原始 payload、内容指纹和时间。
- `source_import_batch`：批次级记录数、成功数、失败数和文件信息。
- `employer_entity_mapping`：原始公司名到既有 `employer_entities` 的映射、证据、置信度和审核标记。
- `fusion_canonical_jobs`：融合层岗位实体，不修改现有 `jobs.job_id`。
- `fusion_source_job_record`：每个原始来源记录与 canonical 岗位的关联。
- `job_match_confidence`：来源记录两两匹配证据。
- `job_field_enrichment`：字段补全的旧值、新值、来源和置信度。
- `job_quality_scores`：来源可信度、完整度、新鲜度、一致性和官方验证分项。
- `data_enrichment_queue`：公司规范化、岗位去重、字段补全等可重试任务。

旧库初始化时会先补齐 `company_source_registry` 的来源质量列，再执行 schema 索引创建，解决旧库兼容性问题。没有删除列、表或数据。

## 去重和补全规则

岗位匹配顺序为：

1. 规范化申请/详情 URL 完全一致：`EXACT_MATCH`。
2. 同一公司、职位名和地点一致，并且正文一致或高度相似：`HIGH_CONFIDENCE`。
3. 职位名相似且地点相容：`POSSIBLE_MATCH`，进入待审核队列。
4. 其余记录：`NO_MATCH`，保留为独立 canonical 岗位。

字段选择优先级为官方来源、多个来源一致、单一来源。融合层只写自己的 canonical 字段和审计表，不静默回写生产岗位。空值不会覆盖非空值，来源消失也不会关闭生产岗位。

质量分：

```text
quality_score =
  source_trust              * 30%
  + field_completeness      * 25%
  + freshness               * 20%
  + cross_source_consistency* 15%
  + official_verification   * 10%
```

等级：A >= 82，B >= 65，C >= 45，D < 45。A/B 是融合层默认可展示候选；C 进入补全队列；D 只保留审计，不会删除或批量关闭生产岗位。

## 报告

已生成：

- `reports/source_overlap_analysis.csv`：来源两两共同公司、共同岗位、重复率和字段互补指标。
- `reports/employer_merge_candidates.csv`：公司原名称、候选主体、匹配理由、置信度和审核标记。
- `reports/job_deduplication_report.csv`：试运行原岗位数、canonical 数、合并比例和误匹配风险。

这些报告可以用同一命令重新生成，报告生成不会写入生产岗位。

## 运行方式

在配置好四个必需密钥并指定数据库目录后：

```bash
JOBRADAR_DATA_DIR=/opt/job-radar-beta/data \
python3 app/job_radar.py data-fusion --companies 100 --jobs 5000

python3 app/job_radar.py data-fusion-report
```

`data-fusion` 每次都会先对全部既有来源记录执行幂等原始仓库回填，再按上限执行 canonical 试运行。重复运行不会增加 `raw_job_source_record` 或 `fusion_canonical_jobs` 数量。

显式迁移入口：

```bash
python3 app/migrations/20260725_data_fusion_phase1.py
```

如需撤销本阶段旁路资产，可使用下列显式命令。它只清理新增融合表中的行，绝不影响生产岗位、10 个表格来源记录、用户、收藏/投递关系或历史版本：

```bash
python3 app/migrations/rollback_20260725_data_fusion_phase1.py --confirm
```

超级管理员可读取：

```text
GET /api/v2/admin/data-fusion
```

接口只返回资产统计和旁路运行说明，不向普通用户暴露来源链接或原始表格内容。

## 测试结果

已覆盖并通过：

- 原始记录完整保留；
- 重复运行幂等；
- 公司映射证据写入；
- 同一岗位多来源关联；
- 岗位数量不下降；
- 融合不修改既有来源记录。

专项回归：

```bash
python3 tests/test_data_fusion.py
```

## 下一阶段建议

1. 先处理 `POSSIBLE_MATCH` 和 `COMPANY_NORMALIZATION` 队列，人工确认后再扩大到 1,000 家。
2. 对 C 级岗位补抓公开详情页，但仍只写入 `job_field_enrichment` 和融合层。
3. 将来源健康、官方验证和毕业生资格分类关联到 `job_quality_scores`，再评估是否需要为岗位资产层提供独立读取接口。
4. 在对比报告和回滚演练完成前，不切换任何公司的生产主来源。
