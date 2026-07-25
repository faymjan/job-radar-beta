# 公司来源统一调度

## 事实源与边界

`company_source_registry` 是生产调度的唯一事实源。`app/ats_sources.json` 只负责首次种子登记，
不会决定后续轮询范围。新增公司原则上只新增注册表记录，不新增公司专属采集器。

`company_source_assets` 是公司来源治理的完整资产池，不是调度队列。截至 2026-07-25，
上游 9,865 个来源公司名称规范化为 9,771 个公司实体，全部进入资产池；其中 8,499 家已有
网页或投递链接证据，1,272 家只有文档来源证据。`company_source_evidence` 保存公司与证据
URL 的多对多关系，同一集团招聘入口可以服务多个子公司，不会因 URL 去重把其他公司关系丢掉。

`source_company_leads` 单独保存没有可靠岗位标题的公司级招聘记录。当前腾讯公开投递表已
保存 2,703 条此类线索并归并为 2,145 家公司。它们会进入完整公司资产池和来源发现流程，
但在核实到具体职位前不会进入普通用户岗位库。

资产只有在官网归属、ATS 类型和 tenant/board key 审核通过后，才以 `verified` 状态关联到
`company_source_registry` 并进入轮询。上游表格意外清空时，资产改为
`historical_preserved`，不删除公司、岗位或来源证据。

注册表至少保存企业、官网、ATS、租户、审核、访问、健康、优先级、最近成功、最近岗位数、
处理阶段、下次轮询、重试时间和错误码。每次执行另写入 `company_source_sync_runs`，保留触发
方式、适配器、尝试次数、耗时及新增、变更、关闭、重开数量。

## 调度流程

1. 只选择 `review_status=verified` 且 `sync_enabled=1` 的来源。
2. 将注册表行编译成统一适配器契约，由 `ats_type` 分发。
3. 网络读取并发执行，同一 ATS 受速率预算约束；SQLite 写入通过单写者锁串行提交。
4. 网络或解析失败按指数退避重试，失败后保留上次成功数据。
5. 空结果或低于上轮 35% 的快照进入隔离，不关闭历史岗位。
6. 健康快照只关闭本来源消失且没有其他有效来源继续证明在招的岗位。
7. 成功同步后运行确定性岗位拆分；无原文证据、证据冲突和重复风险候选不自动公开。

## 状态口径

- `ready`：最近同步成功，等待下轮。
- `queued` / `syncing` / `normalizing`：本轮处理中。
- `retry_scheduled`：网络、解析或写入失败，已安排重试。
- `quarantined`：空快照或数量骤降，历史数据受保护。
- `waiting_adapter`：ATS 已识别，但适配器尚未实现。
- `waiting_authorization`：来源需要正常登录、扫码或验证码授权。
- `paused`：超级管理员主动暂停。

`waiting_adapter` 与 `waiting_authorization` 不是采集故障，不累计失败次数。

## 新增来源

1. 从现有岗位申请链接、企业 careers 页面或公开搜索结果进入发现候选池。
2. 核验企业官网归属、公开访问边界、ATS 类型和 tenant/board key。
3. 复用已实现适配器进行一次只读验证，检查字段和数量。
4. 超级管理员批准后设置为 `verified`，下一轮调度自动纳入。
5. 相同岗位使用来源 ID、requisition ID、规范 URL、公司域名、职位/地点和正文指纹去重。

未实现的新 ATS 先保留为 `adapter_pending`。只有需要新的协议解析能力时才增加通用适配器，
不得为单家公司复制一份采集代码。

## 运维命令

```bash
# 立即遍历全部已启用、已审核的公司来源
python3 app/job_radar.py monitor-company-sources

# 定时器只运行已到计划时间的来源
python3 app/job_radar.py monitor-company-sources --due-only

# 单来源排障，不修改数据
python3 app/job_radar.py monitor-company-sources --source ats:greenhouse:figma --dry-run
```

超级管理员来源中心提供同一调度入口，并每 20 秒刷新健康、处理阶段、重试时间和公司/岗位
分层；完整公司资产池单独提供检索、核实状态和分页。普通管理员和用户不返回来源 URL、
租户、授权状态或运行审计。
