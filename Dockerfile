# ---- UI build ----
FROM node:26-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY frontend/ ./
RUN HZ_OUT_DIR=/ui/dist npx vite build

# ---- runtime ----
FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data BACKUP_DIR=/backups STATIC_DIR=/app/static \
    HOME=/tmp NPM_CONFIG_CACHE=/tmp/npm UV_CACHE_DIR=/tmp/uv
# nodejs/npm + uv only so stdio MCP servers (npx / uvx) can run.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends nodejs npm ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt uv
COPY backend/app ./app
COPY --from=ui /ui/dist ./static
RUN useradd -r -u 1000 tether && mkdir -p /data /backups && chown tether /data /backups
USER tether
VOLUME /data
EXPOSE 8000
# Loopback-only health probe; with backend TLS on it skips certificate checks (the proxy pins the cert).
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,ssl,urllib.request as u;t=bool(os.environ.get('TLS_CERT_FILE'));u.urlopen(('https' if t else 'http')+'://127.0.0.1:8000/api/health',context=ssl._create_unverified_context() if t else None)"
ENTRYPOINT ["tini", "--"]
# Forwarded headers are trusted only from FORWARDED_ALLOW_IPS (the reverse proxy; set by the compose file).
ENV FORWARDED_ALLOW_IPS=127.0.0.1
# app/__main__.py runs uvicorn (proxy headers on, no server header) and adds HTTPS when TLS_CERT_FILE is set.
CMD ["python", "-m", "app"]
