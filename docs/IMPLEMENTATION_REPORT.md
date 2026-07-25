# 第一阶段实施报告

## 结果

现有系统原本只保存届别 JSON 和校招批次信号，没有并列的往届资格与证据模型。本阶段完成旁路资格分类、通用用人单位、来源多对多、招聘批次/公告、目标人群级迁移、快照统计、Feature Flags、盘点与安全迁移入口。线上岗位查询未改变。

数据库 schema 从 11 增量升级到 12。迁移前后均为 15,397 条 `jobs`、16,662 条 `job_openings`、17,099 条来源记录、4 个用户和 0 条投递；没有修改现有 ID、URL 或用户关系。

## 运行

```bash
python3 app/migrations/20260725_graduate_employment_phase1.py
python3 app/job_radar.py classify-graduate-jobs
python3 app/job_radar.py graduate-inventory --output-dir reports
python3 app/migrations/20260725_graduate_employment_phase1_rollback.py
```

资格证据在 `job_graduate_eligibility` 的 positive/negative evidence 字段查看。来源发现继续使用 `source-discovery`；首批影子同步由 `company_source_migrations` 白名单和 `employer_audience_migrations` 独立状态控制。

## 数据基线

9,771 条公司资产全部映射为用人单位实体并保留 9,771 条来源名 alias。有效岗位旁路分类：应届 11,473、在校实习 2,157、多届范围 314、明确应往届均可 5、明确往届 7、未知 1,360、成熟社招 41。分类没有改变生产可见性。

十个文档来源仍全部登记。当前来源记录主要依赖 `xiaolin=10,000`、`fs24=3,304`、`td1=1,567`、`td4=562`；四个来源尚为 0 条，两个 WPS 各 1 条。往届和应往届的官方控制率当前接近零，不能用总体应届覆盖掩盖；这也是下一阶段必须补公告正文和公共招聘渠道的原因。

## ATS 与首批队列

现有链接识别为 Greenhouse 8 家、Lever 1 家、Ashby 2 家、Workday 12 家、Oracle 2 家、Workable 2 家、普通官网 8,472 家、未知 1,272 家。按可验证岗位覆盖价值建议下一批优先 Greenhouse、Lever、Ashby，同时为 Workday 修复租户接口。

`reports/source_transition_candidates.csv` 给出首批 100 个来源发现候选；现有 20 个公司已处于公司级 `SHADOW_SYNC`，没有任何 `OFFICIAL_PRIMARY`。首次重跑后 16 个来源中 12 个健康，影子抓到 1,703 条官方岗位；4 个 Workday 来源仍为 HTTP 400。目标人群快照累计记录应届 825、往届 323、应往届同时符合 317、一般毕业生 1,442。共享来源和重试会产生多份快照，上述数字不能直接相加为独立岗位。

这 20 个以海外技术公司和易识别 ATS 为主，尚不能代表央国企、医院、高校等全部类型，因此只能算技术验证批，不能宣称已完成全国代表性覆盖。

## 主要修改

新增 `graduate_eligibility.py`、`graduate_data.py`、`graduate_inventory.py`、迁移与回滚脚本、资格回归测试及五份报告。修改 `schema.sql`、`config.py`、`store.py`、`tasks.py`、`source_migration.py`、`server.py`、CLI 和前端类型。

## 风险与未完成

- 历史表格没有保留足够的往届资格正文，1,360 条只能标记待确认。
- 四个文档来源仍无结构化岗位，两个来源解析失败；不能虚报为已接入数据。
- 12 个官方来源已健康；4 个 Workday 租户接口仍返回 400，尚需修复。
- 20 个影子单位尚未覆盖所有用人单位类型，且没有达到连续成功条件。
- 用户可见应届/往届筛选、推荐资格门控和前端入口按要求保持关闭，待准确率与影响报告通过后再启用。
- 当前分类以 `jobs` canonical 父记录为基线；拆分岗位继承父记录资格的独立审计仍需在启用用户筛选前补齐。
