# job-radar-beta v4 · Python 服务 + 登录型文档授权浏览器
# 构建上下文 = app/ 目录(见 docker-compose.yml 的 build.context)
FROM python:3.11-slim

WORKDIR /app

# 登录型来源使用隔离 Chromium 完成扫码授权；日常业务逻辑仍保持轻量 Python。
COPY . /app/
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && python -m playwright install --with-deps chromium

# 数据目录由卷挂载(宿主机 /opt/job-radar-beta/data -> /app/data), 此处确保目录存在
RUN mkdir -p /app/data/source-auth/sessions /app/data/source-auth/credentials \
    && chmod -R 700 /app/data/source-auth

EXPOSE 38080

# 启动 HTTP 服务; 缺少必需密钥时进程会主动退出(非 0)
CMD ["python", "job_radar.py", "serve"]
