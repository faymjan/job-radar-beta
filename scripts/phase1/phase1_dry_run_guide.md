# Phase1 · 来源口径修正与 dry-run 指南 (WorkBuddy-B 修正版)

## 口径修正 (2026-07-29 02:53, WorkBuddy-B)

**废弃**: "代码现有10来源 + 1新增 = 11来源" 的固定假设

**新权威范围**:
- 用户当前 Chrome 中实际打开的 **10 个顶层表格链接**
- 规范化 + 按文档ID去重
- 每个顶层文档内部 **所有 Sheet/Tab 全部扫描和提取**

**WorkBuddy-A fresh manifest 必须返回**:
- `openWorkbookLinkCount=10`
- `uniqueWorkbookCount` (按 provider_document_id 去重)
- `totalInternalSheetCount` (所有文档内部 Sheet 总数)
- 每个文档的全部 Sheet 清单

旧 `config.SOURCES=10` 仅作历史配置参考, 不决定本轮实际范围。

## 等待状态

- **旧 LKG 批次**: `/Users/faymeg/JobRadarData/releases/phase1-release-20260729/` (batch_type=last-known-good, **不得导入**)
- **新 fresh 批次目录**: `/Users/faymeg/JobRadarData/releases/phase1-release-20260729-fresh/` (已创建, 当前为空)
- **等待状态**: `FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY`

## 腾讯文档记录修正

- 正确文档ID: `DSm5KSWxoYUNvcnJu`
- 用户当前URL: `https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=jbc2ep`
- **作废**: 之前报告中的 `tab=BB08J2`
- **原则**: 以文档ID识别顶层文档, 等 WorkBuddy-A 枚举全部 tab, 任何单一 tab 不能代表整个文档

## 两层验证单位

### 顶层文档
- provider (tencent_docs / wps / feishu)
- provider_document_id (如 DSm5KSWxoYUNvcnJu)
- source_id (待对账确定)
- workbook_url (规范化, 不含 tab)

### 内部 Sheet
- sheet_id / tab_id (如 jbc2ep)
- sheet_name
- source_sheet_key = source_id + ":" + provider_document_id + ":" + sheet_id
- parent_source_id
- row_count
- schema_fingerprint (SHA-256)
- SHA-256 (内容哈希)

### 稳定子来源键
`source_id + provider_document_id + sheet_id`

## dry-run 命令 (收到 fresh manifest 后执行)

### 步骤1: 来源对账
```bash
export REPO=/Users/faymeg/Projects/job-radar-beta-phase1-data
export PY=/Users/faymeg/.workbuddy/binaries/python/versions/3.13.12/bin/python3
export MANIFEST=/Users/faymeg/JobRadarData/releases/phase1-release-20260729-fresh/manifest.json
export INPUTS=/Users/faymeg/JobRadarData/releases/phase1-release-20260729-fresh/

# 来源对账 (MATCHED_EXISTING / NEW_SOURCE / CONFIGURED_NOT_OPEN / DUPLICATE_LINK / ACCESS_BLOCKED)
$PY $REPO/scripts/phase1/phase1_source_reconciliation.py --manifest $MANIFEST
```

### 步骤2: 两层边到边验证
```bash
# 顶层文档 × 内部 Sheet 验证 (8项)
$PY $REPO/scripts/phase1/phase1_validator.py --manifest $MANIFEST --inputs $INPUTS
```

### 步骤3: 逐 Sheet dry-run (不导入)
对每个 Sheet 执行 dry-run, 不写入临时库:
- SHA-256 一致性
- 行数一致性
- schema_fingerprint 一致性
- source_sheet_key 稳定性
- 同文档不同 Sheet 不互相覆盖
- 空 Sheet 不生成清空操作
- 抓取失败不使 LKG 失活

### 步骤4: 通过的 Sheet 实际导入临时库
```bash
export DATABASE_URL=postgresql://faymeg@127.0.0.1:55441/jobradar_phase1_release_data_test
export DATABASE_BACKEND=postgresql
export PYTHONPATH=$REPO/app:$REPO/client_sync
# (导入命令待 fresh manifest 到达后确定, 取决于 WorkBuddy-A 产出的 Sheet 快照格式)
```

### 步骤5: 刷新流程
```bash
bash $REPO/scripts/phase1/phase1_refresh_flow.sh
```

### 步骤6: 差异查询
```bash
psql -h 127.0.0.1 -p 55441 -U faymeg -d jobradar_phase1_release_data_test \
  -f $REPO/scripts/phase1/phase1_diff_queries.sql
```

## 关键约束 (必须保证)

1. **同文档不同 Sheet 不互相覆盖** (不同 source_sheet_key)
2. **同 Sheet 重复导入幂等** (相同 source_sheet_key + content_hash)
3. **空 Sheet 不生成清空操作** (row_count=0 跳过)
4. **抓取失败不使 LKG 失活** (fetch_status != ok 标记, 不删除已有)
5. **同文档不同 tab 链接不重复计算顶层文档** (按 provider_document_id 去重)
6. **不得导入旧 LKG 批次冒充本轮更新**
7. **CONFIGURED_NOT_OPEN 来源本轮不得伪装成已更新**

## 临时库纪律

`jobradar_phase1_release_data_test` @ 55441 保留:
- fresh manifest 到达前**不得导入**
- 不连接 5432, 不修改 jobradar_local, 不改密码, 不 provisioning
- 任务中断或最终不再使用**必须删除**
- 最终 `temporary_database_remaining=0`

## 新文档登记 (若 manifest 确认有 NEW_SOURCE)

只允许在独立 worktree 准备 source registration 小提交:
- 稳定 source_id
- provider / provider_document_id / 文档名称
- 子 Sheet 映射规则
- 配置一致性测试
- **不得**修改公司治理/推荐/页面/Codex 收口逻辑
