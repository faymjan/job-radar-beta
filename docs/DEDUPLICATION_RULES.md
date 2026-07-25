# JobRadar 三层去重规则

## 第一层：上传批次幂等

权威表：

- `sync_upload_receipts_v2`
- `sync_source_uploads`

数据库约束：

```text
UNIQUE(client_id, idempotency_key)
UNIQUE(source_id, source_payload_hash, snapshot_scope)
```

语义：

1. 同一客户端、同一显式 `idempotency_key` 只创建一个 v2 回执。
2. 同一客户端使用不同幂等键重复相同业务数据包时，在串行预留事务中返回已有回执；
   真正的数据唯一性仍由来源级唯一约束保证。
3. 不同客户端上传相同来源数据包时，只有一个来源预留成功；另一请求返回
   `DUPLICATE`，不会再次 staged。
4. `dry-run` 和真实上传使用不同唯一范围，dry-run 不阻止之后的正式提交。
5. 幂等键和来源数据竞争由 SQLite 唯一约束与 `BEGIN IMMEDIATE` 仲裁。
6. `FAILED` 回执不阻止同一 payload 的安全重试；失败的来源预留可由新回执重新领取。

`request_hash` 覆盖完整签名请求；`payload_hash` 只覆盖 `sync_mode + sources`，
不受客户端、nonce、timestamp 和 idempotency key 变化影响。

## 第二层：同一来源记录 UPSERT

权威表：`job_source_records`。

稳定 `source_record_key` 优先级：

1. `source_record_key`
2. `source_job_key`
3. `external_job_id`
4. `external_requisition_id` / `requisition_id`
5. `source_job_id`
6. `external_application_id`
7. `permanent_row_id`
8. 原始 `job_id`
9. 来源、规范化公司、职位、地点、申请 URL、批次和 requisition 的 SHA-256 指纹

数据库约束：

```text
UNIQUE(source_id, source_record_key)
PRIMARY KEY(source_id, job_id)
```

写入使用 SQLite `INSERT ... ON CONFLICT DO UPDATE`：

- 不存在：`INSERT`，`revision_number=1`。
- 内容哈希相同：`SKIP`，只刷新 `last_seen_at` 和上传客户端。
- 内容变化且 `source_updated_at` 更新：`UPDATE`，revision 加一。
- 时间更旧：当前记录不被覆盖，写入 `source_record_conflicts` 的
  `STALE_IGNORED` 证据。
- 相同来源更新时间但内容不同：当前记录不被覆盖，写入 `PENDING` 冲突。

每个有效 revision 追加到 `source_record_revisions`。一个来源记录始终只关联一个
有效生产岗位。

## 第三层：跨来源 canonical 匹配

生产 `jobs` 继续承担当前 canonical 岗位权威，不以旁路融合表替换产品读取。

自动匹配顺序：

1. 相同公司主体和 `external_requisition_id`：`EXACT_MATCH`，置信度 1.00。
2. 相同规范化官方岗位 URL：`EXACT_MATCH`，置信度 1.00。
3. 相同规范化申请 URL：`EXACT_MATCH`，置信度 0.99。
4. 相同 employer、title、location、campaign：`HIGH_CONFIDENCE`，0.96。
5. 相同 employer、title、location、JD 指纹：`HIGH_CONFIDENCE`，0.93。
6. 只有 employer、title、location 相同：`POSSIBLE_MATCH`，0.72。
7. 其余：`NO_MATCH`。

处理：

- `EXACT_MATCH` 和达到上述明确阈值的 `HIGH_CONFIDENCE` 关联现有 `jobs.job_id`。
- `POSSIBLE_MATCH` 不自动合并，写 `sync_job_match_audit` 和
  `JOB_DEDUPLICATION` 审核任务，两个岗位继续展示。
- `NO_MATCH` 创建新生产岗位。
- 多个来源通过 `job_source_records` 关联同一 `jobs`；前端只展示一条岗位。

## 防误合并与状态保护

- 申请 URL 只在标准化后完全一致时自动匹配。
- employer/title/location 没有批次或 JD 一致证据时只进入可能重复。
- 去重从不删除来源证据。
- 来源记录消失不直接关闭岗位。
- `INCREMENTAL` 包中的缺失没有任何关闭语义。
- `FULL_SNAPSHOT` 仍受空结果、异常下降和连续完整缺失保护。
- canonical 还有其他有效来源时不得因单来源变化关闭。

## 可审计证据

- 批次：`sync_upload_receipts_v2`、`sync_source_uploads`
- 来源修订：`source_record_revisions`
- 来源冲突：`source_record_conflicts`
- canonical 匹配：`sync_job_match_audit`
- 待审核重复：`data_enrichment_queue`
- 字段人工/官方覆盖：`field_overrides`
- 操作人：回执、来源记录 `last_uploaded_by`、任务 audit log
