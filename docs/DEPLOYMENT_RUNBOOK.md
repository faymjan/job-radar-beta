# 部署运行手册

1. 在服务器创建独立目录，例如 `/srv/jobradar`，复制代码和 `deploy/.env.production`，不复制 `.env`、数据库或第三方授权档案。
2. 设置随机的 `SESSION_SECRET`、`SIGN_SECRET`、`CSRF_SECRET`、`SYNC_SECRET`，并通过私密环境注入 PostgreSQL `DATABASE_URL`；生产不要使用示例值。将 `REGISTRATION_MODE` 明确设为 `closed`、`invite` 或 `open`；默认 `closed`，仅在获批 Beta 开放时使用 `open`。
3. 使用独立 Compose project：

```bash
docker compose -p jobradar --env-file deploy/.env.production up -d --build
curl -fsS http://127.0.0.1:38081/api/health
```

4. Nginx 以 `jobpost.fun` 和 `www.jobpost.fun` 单独的 `server_name` 反代到 JobRadar 内部端口，原域名配置保持不变；HTTP 统一 301 到 HTTPS。
5. 使用 PostgreSQL 原生备份与恢复流程，启用日志轮转和 `/api/health` 探活；内置 `backup` 命令仅供 SQLite 兼容测试和历史迁移使用。
6. Hybrid public scope 默认启用；超级管理员仅在显式 `scope=records` 时进入治理口径。

部署配置必须保留 `extra_hosts: ["host.docker.internal:host-gateway"]`。生产数据升级遵循独立的 backup、migration、catalog sync、rebuild、smoke 与 rollback 演练手册；不要用本地库覆盖生产用户域。

部署前必须先做备份，部署后核对原系统域名、JobRadar 域名、登录、注册、岗位列表和同步端点。
