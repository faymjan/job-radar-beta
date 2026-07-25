# JobRadar 同步冲突与字段补全规则

## 基本原则

来源原文、生产 canonical 和人工核实值分层保存。来源变化可以更新来源记录，但不能
无证据覆盖更高优先级的生产字段。

字段优先级：

```text
VERIFIED_OFFICIAL
>
VERIFIED_MANUAL
>
MULTI_SOURCE_CONSENSUS
>
SINGLE_SPREADSHEET
```

## 来源版本冲突

同一 `(source_id, source_record_key)`：

| 情况 | 当前来源记录 | 历史/冲突 | canonical |
|---|---|---|---|
| 内容相同 | 只刷新 last_seen | 不增 revision | 不变 |
| 时间更新、内容变化 | 原子更新 | revision +1 | 按字段规则补全 |
| 时间更旧 | 保留当前 | `STALE_IGNORED` | 不变 |
| 时间相同、内容不同 | 保留当前 | `PENDING` conflict | 不变 |

比较依据是 `source_updated_at`，没有来源时间时才使用入库时间作为兼容回退。

## 空值与稀疏更新

- 空字符串、缺失值不能覆盖 canonical 已有非空值。
- 空 JD 可以成为最新来源原文，但不会清除 canonical 中的人工核实 JD。
- 缺少地点、申请 URL、公告 URL、截止时间、批次或招聘状态时同样不清空已有值。
- 信息不完整的新岗位仍创建并进入普通用户“全部岗位”。

## 人工和官方核实

本地人工核实记录可标记：

```json
{
  "enrichment_type": "MANUAL_VERIFIED_ENRICHMENT"
}
```

服务端转换为 `VERIFIED_MANUAL`，将非空核实字段写入 `field_overrides`。支持的岗位字段
包括公司、职位、地点、行业、批次、JD、申请 URL、公告 URL、截止时间和招聘状态。

官方核实使用 `VERIFIED_OFFICIAL`，优先级高于人工核实。每条 override 保存：

- 目标岗位与字段
- 值及来源类型
- 来源 ID、operator
- confidence、evidence
- verified/created/superseded 时间

普通表格后续同步不会覆盖仍有效的人工或官方核实字段。

## 多人任务冲突

任务状态：

```text
PENDING -> CLAIMED -> COMPLETED | CONFLICT | FAILED
```

- 领取在 SQLite `BEGIN IMMEDIATE` 中完成。
- `claimed_by` 和 `lease_expires_at` 对其他运营者可见。
- lease 到期后自动回到可领取状态。
- 非领取人不能完成任务。
- 领取和完成均写审计日志。

任务锁不是数据正确性的唯一保证。即使 lease 失效，两人都上传：

- 批次唯一约束消除重复数据包。
- 来源稳定键 UPSERT 消除同源重复。
- canonical 匹配消除确认的跨源重复。
- `POSSIBLE_MATCH` 保持分别展示并等待审核。

## 失败与回滚

- staged snapshot 使用临时文件加原子重命名。
- `sync-cron` 原子领取 snapshot。
- 核心批次在单个 `BEGIN IMMEDIATE` 事务内写批次、来源轨迹、来源记录和岗位。
- 任一记录失败时整个核心批次 rollback，回执标记 `FAILED`。
- 另一客户端的独立成功批次可正常提交。
- 失败来源不会触发缺失或关闭判断。
- 上次成功岗位继续通过 last known good 数据展示。

## 全量与增量

`FULL_SNAPSHOT` 只有 `COMPLETE_SUCCESS` 才允许进入缺失判断；空结果和异常下降被隔离。

`INCREMENTAL` 只处理本次新增/更新，包内未出现记录永不视为关闭。

两种模式都不能因单个来源缺失而直接关闭仍有其他有效来源的 canonical 岗位。

