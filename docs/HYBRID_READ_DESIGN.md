# Hybrid Job Read Layer

混合读取是只读叠加层，旧生产查询仍是基线：

```text
legacy search_job_opportunities
        |
        +-- confirmed EXACT_MATCH/HIGH_CONFIDENCE overlay
        |
        +-- unmapped / POSSIBLE_MATCH legacy passthrough
```

`app/hybrid_jobs.py` 只覆盖非空的标题、地点、要求和申请链接字段，保留现有 `job_id`、收藏、投递和历史关系。`POSSIBLE_MATCH`、多 canonical 映射和未融合岗位不会强制合并。

`ENABLE_HYBRID_JOB_READ=0` 默认关闭。开启后，管理员和 `HYBRID_READ_TEST_EMAILS` 中的测试账号才使用混合查询，普通用户仍走旧链路。超级管理员可访问 `GET /api/v2/admin/hybrid-read` 查看旧查询和混合查询的数量、覆盖率、确认重复减少数、未映射数、字段不完整数和资格未知数。

回滚只需关闭环境变量并重启应用，不涉及数据库回滚。
