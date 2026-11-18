# Cairn developer commands. Python: uv. Frontend: npm --prefix web.
.PHONY: install dev backend web test check lint build demo migrate docker clean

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

lint:
	uv run ruff check src tests

check: lint
	npm --prefix web run typecheck
	npm --prefix web run build

build:
	npm --prefix web run build

# Fictional public demo project (demo@example.org / demo-password).
demo:
	uv run python -m cairn.demo

migrate:
	uv run alembic upgrade head

docker:
	docker compose build

clean:
	rm -rf web/dist .pytest_cache .ruff_cache
