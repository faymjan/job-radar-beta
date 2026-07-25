# 服务器上线前审计

目标服务器规格为 8 核、16 GB 内存、270 GB SSD、18 Mbps。当前工作区没有该服务器的 SSH 凭据、运行时指标或 DNS/证书控制权，因此本文件记录审计清单和当前状态，不伪造“已部署”。

上线前由服务器运维执行：

```bash
uname -a
uptime
free -h
df -h
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}'
ss -lntp
nginx -T
ufw status
```

必须确认原系统的容器名、网络、端口、数据库目录、备份目录和 Nginx `server_name`。JobRadar 使用独立目录、Compose project、容器名、网络、数据卷和内部端口。没有确认这些项目之前，不执行生产部署。

当前结论：资源和端口审计待服务器侧执行；原系统未被本地改动。
