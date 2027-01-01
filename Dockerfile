# 安心打卡 · 云平台上的容器镜像
# 任何支持 Docker 的免费/付费平台（Render、Railway、Zeabur、ClawCloud、自己的云主机……）都能直接用
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tools ./tools

# 云盘卷里的 /data 通常归 root 所有，这里直接以容器默认用户运行，启动后按需补权限
RUN mkdir -p /data

# 云平台一般通过 PORT 环境变量指定端口；本地默认 8787
EXPOSE 8787
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8787}"]
