FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    W2V_DATA_DIR=/data \
    PORT=8000

# ffmpeg 需带 libx264 / libass / freetype；fonts-noto-cjk 提供中文字体（含 Bold）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        fonts-noto-cjk \
        fontconfig \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY assets ./assets

# 数据目录：SQLite + 每任务产物；生产环境请挂载持久卷到 /data
RUN mkdir -p /data/jobs /data/assets
VOLUME ["/data"]

EXPOSE 8000

# 就绪检查：/api/meta 会顺带探测 ffmpeg
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/api/meta',timeout=4)"

# 单进程运行：任务队列是进程内线程池，不能开多 worker
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
