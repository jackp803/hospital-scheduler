FROM node:22-alpine AS renderer
WORKDIR /build/desktop
ENV ELECTRON_SKIP_BINARY_DOWNLOAD=1
COPY desktop/package*.json ./
COPY desktop/ ./
RUN npm ci && npm run build:renderer

FROM python:3.12-slim
WORKDIR /app
COPY engine/pyproject.toml ./
COPY engine/scheduler_engine/ ./scheduler_engine/
RUN pip install --no-cache-dir . && mkdir -p /data
COPY --from=renderer /build/desktop/dist /app/static

ENV SCHEDULER_WEB_MODE=1 \
    SCHEDULER_DB_PATH=/data/scheduler.db \
    SCHEDULER_STATIC_DIR=/app/static
EXPOSE 8000
CMD ["python", "-m", "scheduler_engine.sidecar_main", "--host", "0.0.0.0", "--port", "8000", "--db", "/data/scheduler.db", "--web-mode", "--static-dir", "/app/static"]
