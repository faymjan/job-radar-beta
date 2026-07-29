# 全库岗位重复与拆分审计

审计对象：`jobradar_phase1_release_data_test`，`127.0.0.1:55441`。报告由
`app/job_duplicate_audit.py` 生成，覆盖全部公司、岗位、来源记录和 canonical 关联。

## 结果

| 指标 | 数量 |
| --- | ---: |
| jobs | 34,945 |
| job_openings | 16,662 |
| source records | 34,278 |
| fusion source records | 26,462 |
| 组合重复组：公司+标题+地点+招聘类型+届别 | 903 |
| 组合重复额外行 | 933 |
| 公司+标题+地点+投递链接重复组 | 4,058 |
| 完全重复组 | 55 |
| 完全重复额外行 | 56 |
| 受影响公司 | 4,041 |
| 跨来源确认重复 canonical 组 | 2,321 |
| `POSSIBLE_MATCH` | 2,751 |
| 多方向/合集父记录 | 137 |
| 结构化/核验拆分岗位 | 14,122 |
| 公开岗位总数（legacy → Hybrid） | 18,356 → 16,935 |

`source_record_key` 重复组为 0；它仍然是来源记录的长期身份，`row_index` 不参与长期主键。
`POSSIBLE_MATCH` 只进入审核队列，不强制合并。

## 拆分与详情口径

只有存在原文证据且状态为 `structured` 或 `verified` 的 `job_openings` 才作为独立岗位发布；只有方向列表、没有独立证据的父记录保留为招聘合集。公司详情查询将 enrichment、translation、eligibility 历史表先按岗位窗口去重，再参与 JOIN。审计检查了 3,369 个有公开岗位的公司，重复岗位 ID 为 0，分页 `total` 与唯一岗位数一致。

地点使用统一别名：北京/北京市、上海/上海市等归一为城市名，全国各地归一为全国；空白分隔的城市串也会拆分并去重。

截图抽样公司“字节跳动”对应 `company_key=co_729c87507a72a96b1e`。重复展示的岗位样本为
`job_id=j_47e1cda12aa151afcb295623e30a3c56fd21ff50`，投递链接为
`https://jobs.bytedance.com/campus/position?...project=7194661126919358757...`；`td1` 来源记录
`source_job_key:td1:row-2822` 归入 `canonical_job_id=cj_8982fcc9f04ec56a8880f394f5ae`，另一条
`xiaolin` 轨迹保留为来源记录，不因截图相似强制合并。该公司卡片的“北京、上海、杭州、深圳、成都、成都”
重复来自地点集合渲染，现由地点别名和集合归一消除，详情岗位仍按唯一 `job_id` 返回。

完整机器报告：`reports/job_duplicate_audit_20260729.json`。

## 官方公司简介

新增 `company_public_profile_evidence`（migration `0019`）记录摘要、来源类型、URL、抓取时间、来源记录、置信度、发布人和内容哈希。`publish-company-profiles --registry PATH` 是唯一发布入口：URL 必须匹配公司官方域名或已有审计来源，置信度必须在 0..1，验证失败的记录不会生成摘要。发布通过正常 `company_public_summaries` 链路写入，默认不使用 AI。
