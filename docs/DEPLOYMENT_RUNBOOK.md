# 部署运行手册

1. 在服务器创建独立目录，例如 `/srv/jobradar`，复制代码和 `deploy/.env.production`，不复制 `.env`、数据库或第三方授权档案。
2. 设置随机的 `SESSION_SECRET`、`SIGN_SECRET`、`CSRF_SECRET`、`SYNC_SECRET`；生产不要使用示例值。
3. 使用独立 Compose project：

```bash
docker compose -p jobradar --env-file deploy/.env.production up -d --build
curl -fsS http://127.0.0.1:38081/api/health
```

4. Nginx 以 `jobpost.fun` 和 `www.jobpost.fun` 单独的 `server_name` 反代到 JobRadar 内部端口，原域名配置保持不变；HTTP 统一 301 到 HTTPS。
5. 启用 SQLite 持久化、定期 `python3 app/job_radar.py backup`、日志轮转和 `/api/health` 探活。
6. 首次只打开管理员/测试账号的 hybrid read；完成线上数量与详情核对后再评估普通用户开关。

部署前必须先做备份，部署后核对原系统域名、JobRadar 域名、登录、注册、岗位列表和同步端点。
