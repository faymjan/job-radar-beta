# 生产回滚

应用回滚优先级：

1. 将 `ENABLE_HYBRID_JOB_READ=0`，重启 JobRadar，立即恢复旧岗位读取。
2. 停止 JobRadar Compose project，不触碰原系统容器、数据库和 Nginx 原域名。
3. 若同步批次异常，停止 `sync-cron`，保留 last-known-good snapshot；不要删除上传文件。
4. 需要数据库恢复时，先停写入进程，再从最近一次 `VACUUM INTO` 备份恢复到 JobRadar 独立数据卷，完成健康检查后启动。

回滚不删除历史表格、来源记录、canonical 资产或用户行为数据。任何生产恢复都必须记录备份文件、时间、操作者和恢复前后计数。
