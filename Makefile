# Cairn developer commands. Python: uv. Frontend: npm --prefix web.
.PHONY: install dev backend web test test-client check lint audit build demo migrate backup docker \
	docker-up docker-smoke clean e2e

BACKEND_PORT ?= 8810
WEB_PORT ?= 5181

install:
	uv sync
	npm --prefix web install

# Backend with reload on :8810 and Vite on :5181 (Vite proxies /api and /mcp to the backend).
dev:
	@trap 'kill 0' INT TERM EXIT; \
	uv run uvicorn cairn.app:create_app --factory --reload --reload-dir src --host 127.0.0.1 --port $(BACKEND_PORT) & \
	npm --prefix web run dev -- --port $(WEB_PORT) & \
	wait

backend:
	uv run uvicorn cairn.app:create_app --factory --reload --reload-dir src --host 127.0.0.1 --port $(BACKEND_PORT)

web:
	npm --prefix web run dev -- --port $(WEB_PORT)

test:
	uv run pytest

# The notebook client (clients/python, `cairn-client`); not in the default `make test` run.
test-client:
	uv run --with ipython pytest -q clients/python/tests -p no:cacheprovider

# End-to-end checks (docs/CHECKLIST.md): starts its own server from this working tree on port
# E2E_PORT (and the 5 ports after it) with an empty data dir in a temp folder; never touches ./data.
# Needs a web build (made if missing) and Playwright's Chromium (uv run playwright install chromium).
E2E_PORT ?= 9040
e2e:
	CAIRN_E2E=1 CAIRN_E2E_PORT=$(E2E_PORT) uv run python tests/e2e/run.py $(SUITES)

lint:
	uv run ruff check src tests

check: lint audit
	uv run ruff format --check src tests
	npm --prefix web run typecheck
	npm --prefix web run build
	node web/scripts/check-design.mjs
	node web/scripts/check-bundle.mjs web/dist

# Known vulnerabilities in the runtime dependencies (needs network). npm: low-severity reports
# are printed but do not fail the check.
audit:
	uv export --no-dev --frozen --no-emit-project --quiet | uvx pip-audit --disable-pip --progress-spinner off -r /dev/stdin
	npm audit --prefix web --omit=dev --audit-level=moderate

build:
	npm --prefix web run build

# Fictional public demo project (demo@example.org / demo-password).
demo:
	uv run python -m cairn.demo

migrate:
	uv run alembic upgrade head

# A backup of the local dev data (./data) into ./backups (see src/cairn/backup.py).
backup:
	uv run python -m cairn.backup run ./backups

docker:
	docker compose build

docker-up:
	docker compose up -d --build

# Build the image and check it end to end: runs as uid 10001, healthy, serves the demo, a backup
# restored into a fresh volume works. Uses its own names and removes only what it made.
docker-smoke:
	deploy/smoke-test.sh

clean:
	rm -rf web/dist .pytest_cache .ruff_cache
