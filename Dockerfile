# syntax=docker/dockerfile:1.7

# Base images are pinned to an exact version and digest, written out in each FROM line so that
# Dependabot can propose updates (the two python lines must stay the same).
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

# ---- 1. build the web app
FROM node:22.23.5-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 2. build the Python environment (uv is only mounted here; it is not in the final image)
FROM python:3.12.16-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS build
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    uv sync --frozen --no-dev \
    && python -m compileall -q /app/src

# ---- 3. runtime
FROM python:3.12.16-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS runtime
# git keeps the version history of each project folder (History, Restore, Push now).
# safe.directory helps when an admin runs git by hand in the folders (Cairn's own git calls
# ignore the system config, so the folders must belong to the cairn user: see docs/DEPLOY.md).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system safe.directory '/data/vault/*' \
    && useradd --system --uid 10001 --user-group --create-home --home-dir /home/cairn \
       --shell /usr/sbin/nologin cairn \
    && mkdir -p /data /backups \
    && chown cairn:cairn /data /backups

COPY --from=build /opt/venv /opt/venv
COPY --from=build /app /app
COPY migrations/ /app/migrations/
COPY alembic.ini /app/
COPY --from=web /web/dist /app/web/dist

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/cairn
# Production mode: safe defaults (sign-up closed) and startup checks (a strong CAIRN_SECRET_KEY,
# an https CAIRN_BASE_URL). Migrations run on start. For a quick local try, set CAIRN_ENV=dev.
ENV CAIRN_ENV=production \
    CAIRN_DB_INIT=migrate
# Everything that must survive an upgrade is on the /data volume: the database, the attachments
# and the project folders (the source of truth, with their git history).
ENV CAIRN_DATABASE_URL=sqlite:////data/cairn.db \
    CAIRN_ATTACHMENTS_DIR=/data/attachments \
    CAIRN_VAULT_DIR=/data/vault \
    CAIRN_WEB_DIST=/app/web/dist \
    CAIRN_MAX_BODY_MB=2
# uvicorn trusts X-Forwarded-* headers only from this network (the compose network cairn_net,
# where Caddy runs). Override it for another proxy. Never "*" when the port is public.
ENV FORWARDED_ALLOW_IPS=172.30.0.0/24

WORKDIR /app
USER cairn
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
# One worker only: the write gate and the vault committer live in one process (docs/DEPLOY.md).
CMD ["uvicorn", "cairn.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1", "--no-server-header", "--limit-concurrency", "200", \
     "--timeout-graceful-shutdown", "10", "--proxy-headers"]
