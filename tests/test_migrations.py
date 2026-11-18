"""The Alembic migration must create exactly the schema of the models (no drift)."""

from __future__ import annotations

from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect

import cairn.models  # noqa: F401  (registers every table)
from cairn.app import create_app, run_migrations
from cairn.config import Settings
from cairn.db import Base, create_all, get_engine, init_engine


def _skip_search_index(obj, name, type_, reflected, compare_to):  # noqa: ANN001, ANN202
    return not (type_ == "table" and name and name.startswith("search_index"))


def test_migration_matches_models(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    init_engine(url)
    run_migrations(url)
    engine = get_engine()
    assert "search_index" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_object": _skip_search_index})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"models and migrations differ, add a migration: {diff}"


def test_migrate_mode_stamps_a_create_all_database(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'old.db'}"
    create_all(init_engine(url))
    settings = Settings(
        database_url=url,
        secret_key="test",
        db_init="migrate",
        background_jobs=False,
        web_dist=str(tmp_path / "no-dist"),
        attachments_dir=str(tmp_path / "att"),
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").json()["status"] == "ok"
    assert "alembic_version" in inspect(get_engine()).get_table_names()
