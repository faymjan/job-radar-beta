# job-radar-beta v4 · Python 服务 + 可选登录型文档授权浏览器
# 构建上下文 = app/ 目录(见 docker-compose.yml 的 build.context)
# 登录型来源(SOURCE_AUTH_ENABLED=1)需要 Chromium; 关闭时可用 INSTALL_PLAYWRIGHT=0 跳过以加速构建。
FROM python:3.10-slim

ARG INSTALL_PLAYWRIGHT=0
ARG PIP_INDEX_URL=https://pypi.org/simple

WORKDIR /app

# 先复制并安装 Python 依赖,充分利用 Docker 缓存; 业务代码变更不会使这一层失效。
# PIP_INDEX_URL 允许国内服务器使用清华/阿里云等镜像加速构建。
COPY requirements.txt /app/
RUN pip install --no-cache-dir -i "$PIP_INDEX_URL" -r /app/requirements.txt \
    && if [ "$INSTALL_PLAYWRIGHT" = "1" ]; then python -m playwright install --with-deps chromium; fi

# 再复制业务代码
COPY . /app/

# 数据目录由卷挂载(宿主机 /opt/job-radar-beta/data -> /app/data), 此处确保目录存在
RUN mkdir -p /app/data/source-auth/sessions /app/data/source-auth/credentials \
    && chmod -R 700 /app/data/source-auth

EXPOSE 38080

# 启动 HTTP 服务; 缺少必需密钥时进程会主动退出(非 0)
CMD ["python", "job_radar.py", "serve"]
