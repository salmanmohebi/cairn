# syntax=docker/dockerfile:1

# ---- 1. build the web app
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# ---- 2. python runtime
FROM python:3.12-slim AS runtime
# git keeps the version history of each project folder (History, Restore, Push now)
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
COPY migrations/ migrations/
COPY alembic.ini ./
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist web/dist

# Everything that must survive an upgrade is on the /data volume: the database, the figures and
# the project folders (the source of truth, with their git history).
ENV CAIRN_DATABASE_URL=sqlite:////data/cairn.db \
    CAIRN_ATTACHMENTS_DIR=/data/attachments \
    CAIRN_VAULT_DIR=/data/vault \
    CAIRN_DB_INIT=migrate \
    CAIRN_WEB_DIST=/app/web/dist
# CAIRN_BASE_URL is not set: links in MCP results use the URL of each request
# (e.g. http://localhost:8000). Behind a proxy, set it to the public https URL.
# Request bodies are limited inside the app (counted as they stream in, also without a
# Content-Length): CAIRN_MAX_BODY_MB (default 2) for most requests, the import text limit (5 MB)
# for imports and check reports, CAIRN_MAX_ATTACHMENT_MB for figure uploads. A proxy in front can
# limit them too (e.g. nginx client_max_body_size 16m).
ENV CAIRN_MAX_BODY_MB=2
VOLUME ["/data"]
EXPOSE 8000
CMD ["uvicorn", "cairn.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
