#!/usr/bin/env bash
# website2video 一键启动：首次运行会创建虚拟环境并安装依赖
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt

exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
