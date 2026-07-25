# 所向有信 · Vue 3 求职工作台

面向中国校招求职者的真实岗位库、公司监控、投递跟进、VIP 画像推荐和定向简历工作台。
Python 继续负责鉴权、Cookie 会话、CSRF、SQLite、数据隔离、采集和评分；Vue 3 负责
`/jobs-next` 及相关交互。正式 `/jobs` 在全部上线验收前继续保留旧版回退。

## 目录
```
job-radar-beta/
├── app/               # Python 服务、SQLite 数据层、采集、评分、邮件队列
│   ├── collectors/    # 登录型文档快照适配器
│   ├── source_orchestrator.py # 注册表驱动的公司来源调度、重试与审计
│   └── static/next/   # Vite 生产构建产物，只能由 pnpm build 生成
├── frontend/          # Vue 3 + TypeScript + Vite + Router + Pinia + Vue Query
│   └── src/
│       ├── api/ components/ router/ stores/ styles/ types/
│       └── features/  # jobs / companies / applications / profile / resumes / account
├── client_sync/       # 登录型文档本机签名同步回退桥
├── deploy/            # Docker、Nginx、systemd 来源监控和邮件定时器
├── tests/             # Python 安全、数据、接口与业务回归
├── docs/              # 架构、覆盖率、监控、设计和定价说明
├── artifacts/         # 浏览器截图及历史验收报告
└── archive/releases/  # 旧发布包归档，不参与当前运行
```

## 快速开始(本地)
```bash
cd app
export SESSION_SECRET=$(openssl rand -hex 24) SIGN_SECRET=$(openssl rand -hex 24) CSRF_SECRET=$(openssl rand -hex 24) SYNC_SECRET=$(openssl rand -hex 24)
export JOBRADAR_DATA_DIR=/tmp/jrb-data SECURE_COOKIE=0
python3 job_radar.py initdb
python3 job_radar.py import-baseline
python3 job_radar.py normalize-openings
python3 job_radar.py enrich-jobs --limit 20
python3 job_radar.py monitor-company-sources
python3 job_radar.py monitor-ncss --pages 2 --detail-limit 40
python3 job_radar.py sync-cron
python3 job_radar.py prepare-notifications
python3 job_radar.py send-notifications
python3 job_radar.py serve
```

管理员在 `/jobs-next/review` 核验拆分候选。普通用户不可访问候选、原文证据和来源信息；正式 `/jobs` 仍保留为回退版本。

`monitor-company-sources` 以 `company_source_registry` 为唯一调度事实源，静态 JSON 只用于首次
登记。当前九个已核验企业来源覆盖 Greenhouse、Lever、Ashby；适配层同时支持 Workday、
SmartRecruiters 和 Workable，并能识别十五类 ATS。所有来源均使用匿名公开招聘接口，不调用
候选人、投递或管理端接口。失败、空快照和数量骤降会重试或隔离，绝不清空历史岗位。
框架与扩展步骤见 [`docs/company-source-orchestration.md`](docs/company-source-orchestration.md)。

公司治理与来源调度严格分层：截至 2026-07-25，`company_source_assets` 完整保存 9,771 家
规范化公司实体及证据状态，其中 8,499 家已有网页/投递证据，1,272 家暂时只有文档证据。
`company_source_evidence` 保存公司与投递/网页证据的多对多关系；只有审核为 `verified` 的
官网或 ATS 来源才关联到 `company_source_registry` 自动轮询。超级管理员可在来源中心检索
全部资产，普通管理员和用户不会获得来源链接。

没有可靠岗位标题的公司级招聘表单独写入 `source_company_leads`。当前腾讯公开投递表已
结构化保留 2,703 条公司级招聘线索，归并为 2,145 家公司，但不会生成名为“招聘信息”的
虚假岗位；后续核实到企业官网或 ATS 后再进入独立岗位同步。

岗位库统一使用“可见招聘目标”计数：`直接单岗位 + 已拆分岗位 + 已明确岗位范围但仍待细分的招聘信息`。真正上游未公开具体岗位的源记录仅保留在治理层。接口明细、页面总数和分页使用同一条查询口径；默认排序优先信息完整、仍可投递的岗位，但不会隐藏真实低完整度记录。当前覆盖率与正式路由切换门槛见 [`docs/data-coverage.md`](docs/data-coverage.md)。

免费用户保留完整岗位库、搜索筛选、岗位详情、想投、投递状态和备注。求职画像、岗位级智能精选、定向简历版本与岗位简历分析只对有效 VIP 开放；所有相关接口都在服务端校验会员状态，不能只靠前端隐藏。

`enrich-jobs` 优先读取官网的 schema.org `JobPosting`，其次只截取同时匹配公司或岗位名称的职责/要求段落。补全结果单独保存在 `job_enrichments`，不会覆盖四来源原始记录；动态列表、登录页、问卷或无法核验的内容会记录失败状态，不会用通用文案填充。

## 关键安全点
- 必需四个密钥（会话、签名、CSRF、同步）; 缺失/演示值 → 拒绝启动。
- 登录真实验证密码; 邀请码一次性; 用户自设密码。
- Cookie Secure/HttpOnly/SameSite; 登录响应不含 session_id。
- 登录型文档只允许超级管理员发起扫码授权；不接收第三方密码，隔离浏览器档案用独立密钥加密，
  支持撤销并全程审计。
- 域名/CORS 统一 https://jobradar.rice.vin。
- VIP 邮件先写队列；只有配置 SMTP 后才真实发送，未配置时明确返回 `smtp_not_configured`。

详见 `CHANGELOG.md`、[`docs/company-source-orchestration.md`](docs/company-source-orchestration.md)、
[`docs/document-source-monitoring.md`](docs/document-source-monitoring.md) 与 `docs/legacy/`。
