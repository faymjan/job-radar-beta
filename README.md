# job-radar-beta v4.1 · SQLite 单容器灰度内测(真实岗位数据)

5 人受邀灰度内测的校招岗位雷达。SQLite 单文件库 + 单容器部署, 先求安全、真实、可用。
v4.1 在 v4 架构(仍 SQLite 单容器, 不重构)基础上接入真实四来源岗位数据并加固采集/授权。

## 目录
```
job-radar-beta/
├── VERSION / CHANGELOG.md / README.md / README.upload.md
├── app/                      # 应用代码(纯标准库)
│   ├── job_radar.py          # CLI: serve / initdb / collect / import-baseline / create-invite / backup / health
│   ├── config.py             # 路径/域名/密钥(强制)/来源/限流
│   ├── store.py              # SQLite 数据访问(按 user_id 隔离)/分页/限流/来源状态
│   ├── auth.py               # 密码哈希 / 会话签名 / CSRF
│   ├── scoring.py            # 资格/能力/偏好三判断 + 可选 DeepSeek
│   ├── tasks.py              # 基线导入 + 每日采集/差异/评分/shadow 推送
│   ├── collectors/           # 四来源适配器(登录态; 不可直读时如实 unavailable)
│   ├── backup.py             # VACUUM INTO 备份/恢复
│   ├── server.py             # HTTP 服务(登录门禁/分页/限流/审计) + 页面渲染
│   ├── pages.py              # 响应式网页(水印/分页/详情/来源状态)
│   ├── schema.sql
│   ├── baseline_jobs.json    # 已验收真实四来源基线池(13,798 条, 非合成)
│   ├── build_baseline.py     # 由 pool_cleaned.json 生成基线数据
│   └── static/               # CSS/JS
├── deploy/
│   ├── docker-compose.yml    # 仅 app 服务(真实 bind 挂载 + 资源限制)
│   ├── Dockerfile
│   ├── compose.sh            # 统一入口(显式 --env-file)
│   ├── systemd/              # 每日采集候选单元(默认不启用)
│   ├── nginx/                # http.conf(证书前) / https.conf(证书后)
│   ├── env.template
│   ├── static-accept.sh      # 纯静态验收(无 Docker)
│   ├── package.sh            # 打包(严格失败 + 运行本地功能验收)
│   └── verify.sh             # 运行验收(需 Docker 主机)
├── tests/test_accept.py      # 本地功能验收(有效断言)
└── tests/real_fixture.json   # 小型代表性样本(来自真实池)
```

## 快速开始(本地)
```bash
cd app
export SESSION_SECRET=$(openssl rand -hex 24) SIGN_SECRET=$(openssl rand -hex 24) CSRF_SECRET=$(openssl rand -hex 24)
export JOBRADAR_DATA_DIR=/tmp/jrb-data SECURE_COOKIE=0
python job_radar.py initdb
python job_radar.py import-baseline          # 导入真实四来源基线池(仅建基线)
python job_radar.py create-invite you@x.com  # 生成一次性邀请码
python job_radar.py serve                   # 访问 http://127.0.0.1:38080
```

## 关键安全点
- 必需三个密钥; 缺失/演示值 → 拒绝启动。
- 登录真实验证密码; 邀请码一次性; 用户自设密码。
- Cookie Secure/HttpOnly/SameSite; 登录响应不含 session_id。
- 域名/CORS 统一 https://jobradar.rice.vin。
- 推送 shadow: 仅记录, 不真实发送。

详见 `CHANGELOG.md` 与 `README.upload.md`。
