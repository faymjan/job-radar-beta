# JobRadar 多客户端同步架构

## 结论

JobRadar 继续采用“本地可信客户端读取登录型表格，云端后端唯一写数据库”的边界。
本次没有建立第二套同步系统，而是在现有 `client_sync -> /api/sync/upload ->
staged snapshot -> sync-cron -> jobs/job_source_records -> Hybrid Read` 链路上增加
独立客户端身份、数据库级幂等、来源记录 UPSERT、事务串行化和审计。

本地客户端始终不持有数据库地址、数据库账号或 SQLite 文件访问权。

## 数据流

```text
运营者 A 本地导出 ─┐
                   ├─ HTTPS + client HMAC ─> /api/sync/upload
运营者 B 本地导出 ─┘                              |
                                                    v
                                   客户端/nonce/回执/来源包唯一预留
                                                    |
                                                    v
                                      原子 staged snapshot 文件
                                                    |
                                                    v
                              sync-cron + SQLite BEGIN IMMEDIATE
                                                    |
                         ┌──────────────────────────┼──────────────────────┐
                         v                          v                      v
                source_import_batches      job_source_records          jobs
                 来源批次与收据             原始来源当前版本       生产 canonical
                         |                          |                      |
                         └──────────────────────────┴──────────> 普通用户 API
```

## 独立客户端身份

新增 `sync_clients`：

- `client_id` 是每台可信客户端的稳定身份。
- `client_name` 标识设备。
- `operator_name` 标识运营者。
- `secret_hash` 只保存高熵密钥的 SHA-256 摘要。
- `status=REVOKED` 后该客户端立即不能签名上传，其他客户端不受影响。
- 每次有效请求更新 `last_seen_at`。
- 非测试环境拒绝为第二个 active client 注册相同 `secret_hash`，防止两台电脑长期共用密钥。

服务端从环境变量 `SYNC_CLIENT_SECRETS_JSON` 读取实际 HMAC 密钥。例如：

```json
{
  "FAYMEG_MAC": {
    "client_name": "FAYMEG_MAC",
    "operator_name": "Operator A",
    "secret": "<independent-random-secret>"
  },
  "PARTNER_MAC": {
    "client_name": "PARTNER_MAC",
    "operator_name": "Operator B",
    "secret": "<another-independent-random-secret>"
  }
}
```

真实密钥不写入数据库、日志、上传数据包或仓库。旧单客户端环境在未配置
`SYNC_CLIENT_SECRETS_JSON` 时仍可使用 `SYNC_SECRET`，用于平滑迁移。

本地客户端优先读取 `SYNC_CLIENT_SECRET`，旧 `SYNC_SECRET` 仅作为兼容入口。

## 上传接收与提交

`/api/sync/upload` 的处理顺序：

1. 检查 Content-Type、payload 大小、来源白名单和 `sync_mode`。
2. 读取 `client_id` 对应的独立密钥，检查客户端是否已撤销。
3. 验证 HMAC、timestamp 和 nonce。
4. 计算请求哈希、业务数据包哈希及每个来源的数据包哈希。
5. 在 `BEGIN IMMEDIATE` 中预留 v2 回执和来源数据包。
6. 只有预留成功的来源才写入原子 staged snapshot。
7. `sync-cron` 原子领取 snapshot，并在一个短写事务中完成批次、来源记录和岗位写入。
8. 提交后回执转为 `COMMITTED`，普通用户 API 直接读取最新数据库。

显式相同 `idempotency_key` 返回原回执。没有显式幂等键的旧客户端仍严格执行 nonce
重放拒绝。

## SQLite 并发保护

当前数据库引擎仍是 SQLite：

- `PRAGMA journal_mode=WAL`，读请求不被正常同步写事务长期阻塞。
- `PRAGMA busy_timeout=15000`，锁等待有明确上限。
- `BEGIN IMMEDIATE` 在批次入库前取得单写锁。
- v2 幂等回执和来源数据包依赖唯一约束竞争，不依赖普通“先查后插”的应用层假设。
- staged 文件使用原子重命名；`sync-cron` 再以原子重命名领取，避免两个 cron
  同时处理同一文件。
- 批次内任一来源记录失败时回滚整个核心入库事务；另一客户端的成功批次可以正常提交。

未来迁移 PostgreSQL 时同步 API 不变，可将 `BEGIN IMMEDIATE` 替换为事务、
`ON CONFLICT` 和必要的 advisory lock。

## 同步模式

`FULL_SNAPSHOT`：

- 只有 `COMPLETE_SUCCESS`/兼容状态 `ok` 参与完整快照逻辑。
- 空结果和异常下降继续使用现有隔离保护。
- 单次来源消失只更新来源轨迹，不直接关闭 canonical 岗位。

`INCREMENTAL`：

- 只新增或更新本次记录。
- 未出现的来源记录不视为关闭。
- 不执行数量下降或缺失关闭判断。

## 普通用户可见性

服务端提交时将来源记录关联到现有 `jobs`、创建新 `jobs`，或在
`POSSIBLE_MATCH` 时创建独立岗位并进入审核队列。上传不会只停留在 raw 表：

- 信息不完整岗位保持可见，并沿用“信息待补充”标记。
- 资格未知岗位保持可见，并沿用“招聘对象待确认”标记。
- `POSSIBLE_MATCH` 在审核前分别可见。
- 普通用户 API 直接查询 SQLite，没有需要重建前端或重启后端的岗位缓存。
- `ENABLE_HYBRID_JOB_READ` 关闭时恢复旧读取；来源入库结果仍由 legacy
  passthrough 保持可见。

## 多人任务协作

`data_enrichment_queue` 增加来源、领取人、领取时间、lease 到期时间和完成时间。

- `claim_data_enrichment_task()` 在 `BEGIN IMMEDIATE` 中原子领取。
- `CLAIMED` lease 过期后回到 `PENDING`。
- 完成状态支持 `COMPLETED`、`CONFLICT` 和 `FAILED`。
- 领取和完成写入 `audit_logs`。
- 可通过 `list_data_enrichment_tasks(operator_id=...)` 按运营者查看。
- 超级管理员后端提供 `GET /api/v2/admin/data-tasks`、`POST .../claim`
  和 `POST .../{task_id}/complete`；本阶段不增加或改动前端页面。

任务 lease 只减少重复劳动；即使两人同时处理，上传回执、来源 UPSERT 和 canonical
匹配仍提供最终数据库正确性。

## 兼容性

- 原有 10 个表格来源 ID 保留并由 `client_sync` 支持。
- 旧 `sync_upload_receipts` 保留作兼容报告，v2 表是并发幂等权威。
- 旧 `jobs` 主键、收藏、投递和历史关系不迁移、不重写。
- `OFFICIAL_PRIMARY` 未切换。
- 本次不涉及云端部署、ATS、公司扩张或前端产品功能。
