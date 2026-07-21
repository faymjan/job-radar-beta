# job-radar-beta v4 · Dockerfile(SQLite 单容器, 纯标准库, 无需 pip 安装)
# 构建上下文 = app/ 目录(见 docker-compose.yml 的 build.context)
FROM python:3.11-slim

WORKDIR /app

# 仅复制应用代码(无编译步骤、无外部依赖)
COPY . /app/

# 数据目录由卷挂载(宿主机 /opt/job-radar-beta/data -> /app/data), 此处确保目录存在
RUN mkdir -p /app/data

EXPOSE 38080

# 启动 HTTP 服务; 缺少必需密钥时进程会主动退出(非 0)
CMD ["python", "job_radar.py", "serve"]
