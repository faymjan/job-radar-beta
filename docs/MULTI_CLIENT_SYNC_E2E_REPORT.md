# 多客户端同步最终端到端验收

## 结论

**PASS**

验收日期：2026-07-25  
范围：本地测试数据库、正式 HTTP 同步接口、服务端 sync-cron、普通用户岗位接口。  
不包含：云端部署、ATS 扩展、用人单位扩张、前端产品改版。

## 最终指标

| 指标 | 结果 |
|---|---:|
| upload_request_count | 17 |
| committed_batch_count | 12 |
| duplicate_batch_count | 3 |
| inserted_source_record_count | 8 |
| updated_source_record_count | 2 |
| skipped_source_record_count | 2 |
| canonical_job_created_count | 7 |
| canonical_job_linked_count | 1 |
| possible_match_count | 1 |
| conflict_count | 1 |
| visible_job_count_before | 1 |
| visible_job_count_after | 8 |

## 场景结果

| 场景 | 结果 |
|---|---|
| 同来源、同 stable key、同内容、不同客户端 | 只有 1 条来源记录，重复数据包不提交 |
| 同来源、同内容、只有 source_updated_at 更新 | SKIP，revision 不增加 |
| 同来源、同 stable key、较新内容 | 当前记录只有 1 条，revision 从 1 增至 2 |
| 同来源更新时间、不同内容 | 当前值保留，冲突记录 1 条 |
| 不同来源、同申请 URL | 2 条来源记录关联同一 canonical，前端只展示 1 条 |
| 不同来源、相似但不确定 | 1 条 POSSIBLE_MATCH，两个岗位分别展示 |
| 人工核实非空 JD 后上传空 JD | canonical 人工 JD 保留 |
| 两客户端同时提交同一 FULL_SNAPSHOT | 只有 1 个 staged/commit |
| 一个失败批次、一个成功批次 | 失败批次无半批数据，成功批次正常提交 |
| 信息不完整新岗位 | 普通用户可见，`partially_public` |
| 提交后不重启立即查询 | 普通用户列表和详情立即可读 |
| Hybrid Read 关闭再开启 | 旧读取可恢复，重新开启后数据完整 |
| 客户端单独撤销 | CLIENT_B 返回 403，CLIENT_A 不受影响 |

## 数据保护

- 原有岗位 ID 集合是验收后岗位 ID 集合的子集。
- 原有投递记录逐字段不变。
- 原有岗位历史记录逐行不变。
- `POSSIBLE_MATCH` 未强制合并。
- 失败批次对应岗位和来源批次均为 0。
- SQLite `PRAGMA journal_mode=wal`。
- 数据库只保存客户端 `secret_hash`，不保存测试 HMAC 明文。

## 普通用户可见性

验收在服务进程不重启的情况下，先完成上传和 server-side commit，再由普通用户会话查询：

- 列表能读取新增岗位。
- 详情接口能读取跨来源 canonical 岗位。
- 信息不完整岗位继续显示。
- 已确认跨来源同岗位只显示一次。
- 前端无需重新构建。

JobRadar 岗位接口没有岗位结果缓存；批次事务提交后，后续请求直接读取当前 SQLite。

## 测试命令

```bash
python3 tests/test_multi_client_sync_e2e.py
python3 tests/test_local_sync_visibility_e2e.py
python3 tests/test_accept.py
python3 tests/test_data_fusion.py
python3 tests/test_beta_closeout.py
python3 tests/test_graduate_employment_phase1.py
python3 -m compileall -q app tests client_sync
```

双客户端 E2E、单客户端可见性、完整 `test_accept.py`、数据融合、Beta 收口、
毕业生模型和 Python 编译均通过。完整验收同时确认：

- 13,675 条真实基线岗位二次导入新增为 0。
- 当前 10 个表格来源继续保留。
- 首次同源同步 occurrence 数量不翻倍。
- 无显式幂等键的旧客户端 nonce 重放返回 409。
- 显式幂等键重复请求返回原回执。

## 七个问题

1. 两名运营者能否同时上传同一来源：**能**。数据库唯一预留和单写事务决定唯一提交者。
2. 同一来源同一记录是否只保留一条：**是**。约束为
   `UNIQUE(source_id, source_record_key)`。
3. 不同表格中的同一岗位能否关联同一 canonical_job：**能**。本次以相同规范化申请
   URL 验证，2 条来源记录关联同一生产 `jobs.job_id`。
4. 信息不完整岗位是否仍能展示：**能**。普通用户列表返回
   `information_status=partially_public`。
5. 人工补全是否会被后续表格覆盖：**不会**。人工 JD 由
   `VERIFIED_MANUAL` override 保护。
6. 上传后是否无需重新部署即可被网站读取：**是**。提交后无需改代码、重建前端或重启服务。
7. 当前数据库引擎下并发写入采用什么保护：SQLite WAL、15 秒 busy timeout、
   `BEGIN IMMEDIATE` 单写事务、数据库唯一约束、原子 staged/claim 文件。
