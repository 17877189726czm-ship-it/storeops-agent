# 门店经营智能体 Demo 镜像
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock && pip check

COPY app ./app
COPY dify/prompts ./dify/prompts
COPY static ./static
COPY main.py LICENSE THIRD_PARTY_NOTICES.md ./
COPY .env.example ./.env.example

# 容器内必须监听 0.0.0.0；本地直接运行时 main.py 默认 127.0.0.1
ENV HOST=0.0.0.0 \
    PORT=8000

EXPOSE 8000

CMD ["python", "main.py"]
