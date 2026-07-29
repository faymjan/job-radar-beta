# 客户端同步工具（job-radar-beta v4.1.3）

本目录提供**客户端同步闭环**（验收要求 #一）：在本机（Mac / Windows）读取 8 个唯一文档源
（3 个腾讯文档、3 个 WPS、2 个飞书；用户提交的 9 行链接中 1 行重复，短链是小林飞书表别名）的真实快照导出，
用 `SYNC_SECRET` 做 HMAC 签名后以「状态承载结构」安全上传到服务端。

> 诚实定位（验收 #二）：本工具是「本地快照上传器」，不自动驱动 Chrome/CDP 抓取登录态来源。
> 8 个来源均为登录型，真实抓取由用户在本机完成并导出为快照文件；本工具读取导出文件并签名上传。
> 任一来源导出缺失/不可读 → 诚实标记为 `unavailable`（绝不以合成数据伪造成功）。

## 安全纪律（务必遵守）

- **绝不**把 Cookie / 密码 / Token 写入本工具、日志或发布包。仅依赖**本机 Chrome 登录态**（CDP）。
- 日志只记录计数与元数据，**绝不**打印 Cookie / 快照全文 / `SYNC_SECRET`。
- 上传仅接受 JSON、限制请求体大小（`SYNC_MAX_BODY_MB`，默认 20MB）、使用时间戳 +
  nonce 防重放、服务端校验 HMAC 签名后才落盘（临时文件 → 原子重命名）。

## 重要诚实声明（验收 #一.6）

- 当 **PC 关机**或 **Chrome 登录态过期/未导出**时，对应来源**无法同步**，会诚实标记为
  `unavailable`（状态承载结构），**绝不**以合成数据回填或关闭已有岗位。
- **服务端不能独立读取登录型来源**；所有真实采集都来自本客户端同步的真实导出。
- 服务端定时任务（`sync-cron`）只处理“最近一次成功上传的快照”；若无新快照，
  仅记录「无新客户端快照」，**绝不**把旧快照当作今日实时成功重放。
- 全部来源均为 `unavailable`/`error` 时，客户端**拒绝上传成功快照**（退出码 3）；
  服务端遇到全失败快照记为 `processed_all_failed`，**不**更新出现轨迹/不标记 live_ok/不改变活跃状态。

## 用法

```bash
# 1) 生成快照文件（不读真实登录态时用 --demo 验证闭环）
python sync_client.py generate --demo --out snapshot.json

# 2) 签名并上传（需要 SYNC_SECRET 环境变量，与服务端一致）
export SYNC_SECRET="<与服务端相同的随机密钥>"
python sync_client.py run --server https://jobradar.rice.vin --client-id MYPC

# 或先生成、再上传
python sync_client.py upload --in snapshot.json --server https://jobradar.rice.vin
```

真实模式下 `generate` / `run` 会复用 `../app/collectors` 中已验证的采集器，
读取本机已导出的 8 个来源快照文件；任一来源不可读则标记 `unavailable` 并跳过，**不伪造成功**。

## SYNC_SECRET 密钥管理（验收 #六）

`SYNC_SECRET` **绝不**内嵌于 plist / 任务计划 XML / 脚本 / 发布包。统一由用户私有 keystore 提供：

1. 复制模板：`cp config/keystore.example "$HOME/.config/job-radar/sync.env"`（Windows: `%USERPROFILE%\.config\job-radar\sync.env`）；
2. 编辑填入 `SYNC_SECRET`（与服务端一致）与 `SYNC_CLIENT_ID`；
3. 收紧权限：`chmod 600 "$HOME/.config/job-radar/sync.env"`（Windows 用 `icacls` 限制为当前用户）；
4. `run_sync.sh`（macOS）/ `run_sync.ps1`（Windows）会校验 keystore 存在且权限为 600 后导出密钥，再调用 `sync_client.py`。

## 定时任务与云端边界

- **macOS**：运行 `launchd/install_launch_agent.sh`。它把模板中的本机路径具体化，
  安装并启用 `~/Library/LaunchAgents/com.job-radar.client-sync.plist`，每天运行一次。
  该任务调用 `run_sync.sh`（**不内嵌 `SYNC_SECRET`**，由 `run_sync.sh` 从 chmod 600 的 keystore 读取），
  日志写入 `~/Library/Logs/job-radar/`（**不**长期落在 `/tmp`）。
- **Windows**：`taskscheduler/job-radar-client-sync.xml`（已设 `<Enabled>false</Enabled>`）。
  该任务调用 `run_sync.ps1`（**不内嵌 `SYNC_SECRET`**，由 `run_sync.ps1` 从 keystore 读取）。
  任务计划程序“导入任务”后手动启用。

云端 `deploy/systemd/job-radar-beta-collect.service` 只运行 `sync-cron`：接收、校验、staging、
原子发布和重算。它不调用 Playwright、`verify_all` 或 `capture_public_sources`，也不持有登录 Cookie。
发布包不包含任何密钥或登录凭据。
