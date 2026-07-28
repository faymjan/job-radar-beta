# Phase1 来源口径修正 (WorkBuddy-B 指令)

## 修正时间: 2026-07-29 02:53 (WorkBuddy-B)

## 一、口径修正

**废弃假设**: "代码现有10来源 + 1新增来源 = 11来源"

**新权威范围**:
- 用户当前 Chrome 中实际打开的 **10 个顶层表格链接**
- 规范化 + 按文档ID去重
- 每个顶层文档内部 **所有 Sheet/Tab 全部扫描和提取**

**WorkBuddy-A manifest 必须返回**:
- `openWorkbookLinkCount=10`
- `uniqueWorkbookCount` (按 provider_document_id 去重后的文档数)
- `totalInternalSheetCount` (所有文档内部 Sheet 总数)
- 每个文档的全部 Sheet 清单

旧 `config.SOURCES=10` 仅作历史配置参考, 不决定本轮实际范围。

## 二、腾讯文档记录修正

**正确文档ID**: `DSm5KSWxoYUNvcnJu`

**用户提供的当前URL**: `https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=jbc2ep`

**重要修正**:
- 此前报告中的 `tab=BB08J2` **作废**, 不得作为确定事实
- 当前 tab 为 `jbc2ep`, 但**任何单一 tab 都不能代表整个文档**
- 必须以**文档ID** (`DSm5KSWxoYUNvcnJu`) 识别顶层文档
- 等 WorkBuddy-A 枚举该文档的全部 tab

## 三、暂停旧 LKG 批次导入

**旧批次目录**: `/Users/faymeg/JobRadarData/releases/phase1-release-20260729/`

**旧批次性质** (已核实):
- batch_type = last-known-good 冻结 (非新鲜抓取)
- 10 来源, 仅 4 个有实质数据 (td1/fs24/xiaolin/td4)
- 其余 6 个无 LKG (wps_summary/td_spring26/wps_foreign_june/wps_foreign_july/fs27_early/td27_delivery)
- 来源: SQLite job_source_records, 非本轮 Chrome 抓取

**禁止操作**:
- 不得导入临时库
- 不得作为首发最新数据
- 不得用旧10来源结果冒充当前10个打开文档的完整抓取

**等待新批次**:
- 目录: `/Users/faymeg/JobRadarData/releases/phase1-release-20260729-fresh/`
- 状态: `FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY`
- 当前状态: 目录已创建但为空 (02:49)

## 四、验证单位改为两层

### 顶层文档
- provider (tencent_docs / wps / feishu)
- provider_document_id (如 DSm5KSWxoYUNvcnJu)
- source_id (待对账确定, 见五)
- workbook_url (规范化后的文档URL, 不含 tab)

### 内部 Sheet
- sheet_id / tab_id (如 jbc2ep)
- sheet_name
- source_sheet_key = source_id + ":" + provider_document_id + ":" + sheet_id
- parent_source_id (所属顶层文档的 source_id)
- row_count
- schema_fingerprint (SHA-256 of schema)
- SHA-256 (内容哈希)

### 稳定子来源键
`source_id + provider_document_id + sheet_id`

### 必须保证
1. 同一文档不同 Sheet **不互相覆盖** (不同 source_sheet_key)
2. 同一 Sheet 重复导入**幂等** (相同 source_sheet_key + content_hash)
3. **空 Sheet 不生成清空操作** (row_count=0 跳过, 不影响已有数据)
4. **抓取失败不使 last-known-good 失活** (fetch_status != ok 标记, 不删除已有)
5. **同一文档不同 tab 链接不重复计算顶层文档** (按 provider_document_id 去重)

## 五、来源对账分类 (收到 manifest 后执行)

对当前10个顶层文档逐个分类:

| 分类 | 含义 | 处理 |
|---|---|---|
| MATCHED_EXISTING | 与现有 source 配置匹配 | 复用 source_id |
| NEW_SOURCE | 新文档, 不在旧配置中 | 需正式登记稳定 source_id (仅 source registration 小提交) |
| CONFIGURED_NOT_OPEN | 旧配置存在但不在当前10个打开文档中 | 本轮不得伪装成已更新 |
| DUPLICATE_LINK | 不同链接指向同一文档 | 按文档ID去重, 只算一个顶层文档 |
| ACCESS_BLOCKED | 当前登录态无法读取 | 标记 unavailable, 不伪造成功 |

**不得提前认定新增来源一定是"第11来源"**。10个当前文档里可能是新增一个并替换了旧配置中的一个, 也可能存在重复链接, 必须按 manifest 实证判断。

## 六、临时库保留等待

`jobradar_phase1_release_data_test` @ 55441 保留作为隔离验证目标:
- fresh manifest 到达前**不得导入**
- 不连接 5432, 不修改 jobradar_local, 不改密码, 不 provisioning
- 任务中断或最终不再使用**必须删除**
- 最终 `temporary_database_remaining=0`

## 七、新文档登记 (若 manifest 确认有未登记新文档)

只允许在独立 worktree (`workbuddy/phase1-data-release-isolation`) 中准备 **source registration 小提交**, 内容仅限:
- 稳定 source_id
- provider
- provider_document_id
- 文档名称
- 子 Sheet 映射规则
- 配置一致性测试

**不得**修改公司治理、推荐、页面或 Codex 当前收口逻辑。

## 八、完成状态

返回: `PHASE1_STAGE1_SCOPE_CORRECTED`

继续等待 WorkBuddy-A fresh manifest, 不再要求用户确认"到底10还是11"。
