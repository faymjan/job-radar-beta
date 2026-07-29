# Phase1 · 腾讯文档部分批次验证 (PARTIAL_PROVIDER_BATCH)

- 验证时间: 2026-07-29T03:37:44.873954
- batch_type: `fresh_browser_capture_all_sheets`
- 范围: 仅腾讯文档19 Sheet (飞书/WPS待补)

## 一、来源对账

- openWorkbookLinkCount: **11**
- uniqueWorkbookCount: **11**
- totalInternalSheetCount: **39**
- source_count_note: 11个登录态有效表格文档(含用户补充的DSm5KSWxoYUNvcnJu=牛马学姐2027校招投递表正式版); fs27_early仅Session历史会话出现,可能非当前10个之一,由用户定夺

### 对账统计

| 分类 | 数量 |
|---|---|
| MATCHED_EXISTING | **7** |
| NEW_SOURCE | **1** |
| CONFIGURED_NOT_OPEN | **0** |
| DUPLICATE_LINK | **0** |
| ACCESS_BLOCKED | **3** |

### 顶层文档分类

| 分类 | source_id | provider | doc_id | sheet数 | 可入批次 | 全blocked | 在旧配置 |
|---|---|---|---|---|---|---|---|
| MATCHED_EXISTING | td1 | tencent_docs | DQUNxdHRXcndkeHFK | 2 | 2 | False | 是 |
| MATCHED_EXISTING | td_spring26 | tencent_docs | DQUZ5RUdFd2hveXJm | 5 | 5 | False | 是 |
| MATCHED_EXISTING | td4 | tencent_docs | DRm1QbFBUeFFiakF1 | 2 | 2 | False | 是 |
| MATCHED_EXISTING | td27_delivery | tencent_docs | DSk5mSGV0Z1BEcklw | 4 | 4 | False | 是 |
| NEW_SOURCE | td_niuma_delivery | tencent_docs | DSm5KSWxoYUNvcnJu | 6 | 6 | False | 否 |
| MATCHED_EXISTING | fs24 | feishu | view | 1 | 0 | False | 是 |
| MATCHED_EXISTING | xiaolin | feishu | M7p6bYxFWa3GcXscQ1HcHaAWnod | 6 | 0 | False | 是 |
| MATCHED_EXISTING | fs27_early | feishu |  | 2 | 0 | False | 是 |
| ACCESS_BLOCKED | wps_summary | wps | cgwTrw5tEYiR | 7 | 0 | True | 是 |
| ACCESS_BLOCKED | wps_foreign_june | wps | ck8dh6XKHmg9 | 2 | 0 | True | 是 |
| ACCESS_BLOCKED | wps_foreign_july | wps | csASwdBT78i0 | 2 | 0 | True | 是 |

### CONFIGURED_NOT_OPEN: (无, 旧配置10来源全部在当前文档清单中)

## 二、腾讯文档19 Sheet 验证

- 总Sheet数: **19**
- 通过: **0** | 警告: **0** | 失败: **19**
- 重复source_sheet_key: **0** (必须=0)

### 逐Sheet结果

| source_id | sheet_id | sheet_name | SHA-256 | 行数 | key稳定 | 失败 | 警告 |
|---|---|---|---|---|---|---|---|
| td1 | pxm0u9 | 必看!!使用说明 | ✓ | —/— | ✓ | 1 | 0 |
| td1 | 986nx3 | 27秋招 | ✓ | —/— | ✓ | 1 | 0 |
| td_spring26 | ftwtwz | 必看!!使用说明 | ✓ | —/— | ✓ | 1 | 0 |
| td_spring26 | eno0p4 | 2026春招表 | ✓ | —/— | ✓ | 1 | 0 |
| td_spring26 | BB08J2 | 2026秋招表 | ✓ | —/— | ✓ | 1 | 0 |
| td_spring26 | uou3fn | 求职科普 | ✓ | —/— | ✓ | 1 | 0 |
| td_spring26 | 697ld1 | 2026企业内推 | ✓ | —/— | ✓ | 1 | 0 |
| td4 | 0ors3x | 27届秋招 | ✓ | —/— | ✓ | 1 | 0 |
| td4 | ev4trx | 内推码合集 | ✓ | —/— | ✓ | 1 | 0 |
| td27_delivery | kh2o4d | 2027校招正式版 | ✓ | —/— | ✓ | 1 | 0 |
| td27_delivery | BB08J2 | 2027校招体验版 | ✓ | —/— | ✓ | 1 | 0 |
| td27_delivery | 5zaxmq | 2027实习正式版 | ✓ | —/— | ✓ | 1 | 0 |
| td27_delivery | 6dipzo | 免费笔面试资料 | ✓ | —/— | ✓ | 1 | 0 |
| td_niuma_delivery | o7lb4u | ✅筛选岗位方法 | ✓ | —/— | ✓ | 1 | 0 |
| td_niuma_delivery | BB08J2 | 总表 | ✓ | —/— | ✓ | 1 | 0 |
| td_niuma_delivery | jbc2ep | 国央企（周更） | ✓ | —/— | ✓ | 1 | 0 |
| td_niuma_delivery | 8izlxh | 外企（周更） | ✓ | —/— | ✓ | 1 | 0 |
| td_niuma_delivery | rg50mb | 往届生（周更） | ✓ | —/— | ✓ | 1 | 0 |
| td_niuma_delivery | ffm7do | 笔面试资料 | ✓ | —/— | ✓ | 1 | 0 |

### ✓ source_sheet_key 全部唯一 (同文档不同Sheet不互相覆盖)

## 三、限制遵守

- ✓ 仅验证腾讯文档19 Sheet (provider级部分验证)
- ✓ 未写入 jobradar_local
- ✓ 未冻结新的正式数据基线
- ✓ 未把飞书/WPS判定为失活 (未触发absence logic)
- ✓ 未基于腾讯部分数据执行全局清理
- ✓ 临时库保留待命
- ✓ fs27_early 以 WorkBuddy-A 清单为准 (清单包含, 纳入本轮)

## 四、NEW_SOURCE: td_niuma_delivery

- doc_id: DSm5KSWxoYUNvcnJu
- 名称: 牛马学姐2027校招投递表正式版
- 6 Sheet 全部抓取成功 (can_batch=True)
- 需在独立worktree准备 source registration 小提交
