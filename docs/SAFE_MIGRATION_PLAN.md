# 无停机非破坏性迁移计划

## 前置保护

迁移前备份：`data/backups/pre-graduate-phase1-20260725.sqlite3`，完整性 `ok`，SHA-256 `7f278ceea505711b4ebf3db78cb6a8030c696b9195dae063040df6b73471b7b6`。

迁移脚本 `app/migrations/20260725_graduate_employment_phase1.py` 只运行 `CREATE IF NOT EXISTS`、新增列和旁路回填，并比较 `jobs`、`job_openings`、`job_source_records`、`users`、`applications` 前后数量。任何变化都会失败退出。

回滚脚本不删表，只关闭用户可见开关并将目标人群迁移状态退回 `LEGACY_ONLY`，保留全部证据和审计。

## 分阶段

1. 旧表格继续生产供给；建立实体、资格和来源证据。
2. 从已核验来源选择 100 个发现候选，只对有完整官方入口的 20 个运行影子同步。
3. 分别对 `FRESH_GRADUATE`、`PREVIOUS_GRADUATE`、`BOTH` 生成数量和冲突报告。
4. 连续完整成功、分页与详情完整、无异常下降、匹配和完整度达标后标记 `READY_TO_SWITCH`。
5. 首批切换必须人工确认；默认 `ENABLE_OFFICIAL_PRIMARY_SWITCH=false`。
6. 官方异常自动进入 `FALLBACK_ACTIVE`，使用 last-known-good 与该目标人群的表格兜底。

## 事故规则

只有 `COMPLETE_SUCCESS` 参与关闭判断。零结果、超过阈值的下降、分页失败、详情大量失败、结构变化、请求失败、超时和阻断均只进入异常队列。连续三次完整成功确认缺失前不关闭岗位。

## 恢复

运行回滚脚本后重启服务；现有岗位和用户关系不变。若数据库文件损坏，先校验备份，再在维护窗口恢复整个 SQLite 文件。不得用回滚为理由删除新增审计表。
