# 岗见 JobRadar · Vue 3 灰度工作台

面向中国校招求职者的真实岗位库、公司监控、投递跟进、VIP 画像推荐和定向简历工作台。
Python 继续负责鉴权、Cookie 会话、CSRF、SQLite、数据隔离、采集和评分；Vue 3 负责
`/jobs-next` 及相关交互。正式 `/jobs` 在全部上线验收前继续保留旧版回退。

## 目录
```
job-radar-beta/
├── app/               # Python 服务、SQLite 数据层、采集、评分、邮件队列
│   ├── collectors/    # 登录型文档快照适配器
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
python3 job_radar.py monitor-ats
python3 job_radar.py monitor-ncss --pages 2 --detail-limit 40
python3 job_radar.py sync-cron
python3 job_radar.py prepare-notifications
python3 job_radar.py send-notifications
python3 job_radar.py serve
```

管理员在 `/jobs-next/review` 核验拆分候选。普通用户不可访问候选、原文证据和来源信息；正式 `/jobs` 仍保留为回退版本。

`monitor-ats` 只读取企业公开发布的匿名 GET 职位接口，不调用候选人、投递或管理端接口。当前登记 Figma、Canonical、Coinbase、Dropbox、CoreWeave、Appian、Shield AI、Linear 和 Ashby 九个企业招聘源，实际覆盖 Greenhouse、Lever、Ashby 三种 ATS；适配层也支持 Workable。新增企业必须先完成官网归属、接口可访问性和返回字段审计。测试库从九个已核验源累计实际新增 1,625 条职位，不用估算数或重复展示数冒充新增。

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

详见 `CHANGELOG.md`、[`docs/document-source-monitoring.md`](docs/document-source-monitoring.md) 与 `docs/legacy/`。
