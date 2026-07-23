# 上传与部署说明(job-radar-beta v4.1.2)

> 本说明仅描述"如何把发布包传到服务器并做静态/运行验收"。**当前阶段不自动部署、不接触腾讯云。**

## 1. 本地产物
- `job-radar-beta-v4.1.2-bootstrap.tar.gz`(顶层目录 `job-radar-beta/`)
- `job-radar-beta-v4.1.2-bootstrap.tar.gz.sha256`(SHA-256, 仅一行 `<sha>  job-radar-beta-v4.1.2-bootstrap.tar.gz`)

## 2. 校验后上传(人工执行)
```bash
# 本地核对 SHA-256
sha256sum -c job-radar-beta-v4.1.2-bootstrap.tar.gz.sha256

# 上传到服务器(示例, 由运维执行)
scp job-radar-beta-v4.1.2-bootstrap.tar.gz root@<服务器>:/opt/
ssh root@<服务器>
  mkdir -p /opt/job-radar-beta && tar -xzf /opt/job-radar-beta-v4.1.2-bootstrap.tar.gz -C /opt/
```

## 3. 服务器静态验收(只读, 不部署)
```bash
cd /opt/job-radar-beta
bash deploy/static-accept.sh     # 41 项断言: 无 caddy / app 仅 127.0.0.1:38080 / 无 pg/redis / 真实 bind 挂载 / 资源限制 / 无展开密钥 / 域名统一 / SYNC_SECRET 第四密钥 / client_sync 工具存在 / /api/sync/upload 端点存在 ...
```

## 4. 准备密钥(服务器本地, 明文 .env 务必 chmod 600)
```bash
cd /opt/job-radar-beta/deploy
cp env.template .env
chmod 600 .env
# 编辑 .env 填入四个 ≥16 位随机密钥(SESSION/SIGN/CSRF/SYNC_SECRET)与可选 DEEPSEEK_API_KEY
# SYNC_SECRET 需与客户端同步工具(client_sync/sync_client.py)使用相同的密钥
```

## 5. 客户端同步工具(v4.1.2 新增)
```bash
# 在用户本机(Mac/Windows)运行, 依赖本地 Chrome 登录态
cd client_sync
export SYNC_SECRET="<与服务端相同的密钥>"
export SYNC_CLIENT_ID="MYPC"
python sync_client.py run --server https://jobradar.rice.vin

# 或先生成快照再上传
python sync_client.py generate --out snapshot.json
python sync_client.py upload --in snapshot.json --server https://jobradar.rice.vin
```

## 6. 运行验收(需 Docker 主机)
```bash
cd /opt/job-radar-beta
bash deploy/compose.sh up -d --build   # 统一入口, 显式带 --env-file
# 容器内首次启动会自动导入 app/baseline_jobs.json(真实基线池, 仅建基线)
bash deploy/verify.sh                  # 容器仅 127.0.0.1:38080 + 功能验收
```

## 7. 真正上线(验收通过后, 人工决策)
1. 用 `deploy/nginx/job-radar-beta.http.conf` 签发 Let's Encrypt 证书。
2. 切换为 `job-radar-beta.https.conf`(证书已存在才启用)。
3. `bash deploy/compose.sh up -d`。
4. 生成 5 个一次性邀请码分发给内测用户。
5. (可选)复核并启用 `deploy/systemd/job-radar-beta-collect.{service,timer}` 做每日采集定时(默认不启用)。
6. (可选)在用户本机启用 `client_sync/launchd/` 或 `client_sync/taskscheduler/` 做每日同步(默认禁用)。

> 未接入 EdgeOne 前, Nginx 仅信任 127.0.0.1 的真实 IP; 接入后显式补充其回源 CIDR, 严禁无条件信任客户端 X-Forwarded-For。

---

## 结论(唯一)

**等待 Codex 源文件复核与服务器静态验收。** 本版本为代码与打包产物交付, 尚未在服务器运行、未接触腾讯云、未启动任何部署、未启用 systemd、未改动 Nginx、未签发证书。是否上线由服务器静态验收与人工决策确定。
