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


def test_v1_database_upgrades_and_starts(tmp_path: Path) -> None:
    """A database made by the v1 migration (0001) with content upgrades to head, the app starts,
    and the project gets its folder (SPEC-V2 S.3: startup export of projects without a folder)."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    url = f"sqlite:///{tmp_path / 'v1.db'}"
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    init_engine(url)
    command.upgrade(cfg, "0001")
    now = "2026-01-05 10:00:00.000000"
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash, is_admin, created_at, "
                "updated_at) VALUES ('u1', 'old@example.org', 'Old User', 'x', 1, :t, :t)"
            ),
            {"t": now},
        )
        conn.execute(
            text(
                "INSERT INTO projects (id, slug, name, description, visibility, start_here, "
                "created_at, updated_at, created_by_user_id) VALUES ('p1', 'old-project', "
                "'Old project', '', 'public', 'Hello', :t, :t, 'u1')"
            ),
            {"t": now},
        )
        conn.execute(
            text(
                "INSERT INTO memberships (id, project_id, user_id, role, created_at, updated_at) "
                "VALUES ('m1', 'p1', 'u1', 'owner', :t, :t)"
            ),
            {"t": now},
        )
    settings = Settings(
        database_url=url,
        secret_key="test",
        db_init="migrate",
        background_jobs=False,
        web_dist=str(tmp_path / "no-dist"),
        attachments_dir=str(tmp_path / "att"),
        vault_dir=str(tmp_path / "vault"),
        vault_watch=False,
    )
    with TestClient(create_app(settings)) as client:
        r = client.get("/api/projects/old-project")
        assert r.status_code == 200, r.text
        assert client.get("/api/projects/old-project/status").status_code == 200
    with get_engine().connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    from alembic.script import ScriptDirectory

    assert version == ScriptDirectory.from_config(cfg).get_current_head()
    assert (tmp_path / "vault" / "old-project" / "project.md").is_file()


def test_v1_create_all_database_gets_the_v2_migrations(tmp_path: Path) -> None:
    """A v1 install made by create_all has no alembic_version. Both startup modes must add the
    v2 columns (found in the pilot: stamping head skipped them and the app failed)."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    root = Path(__file__).resolve().parents[1]
    for mode in ("migrate", "create_all"):
        url = f"sqlite:///{tmp_path / f'v1-{mode}.db'}"
        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "migrations"))
        cfg.set_main_option("sqlalchemy.url", url)
        cfg.attributes["configure_logger"] = False
        init_engine(url)
        command.upgrade(cfg, "0001")
        with get_engine().begin() as conn:
            conn.execute(text("DROP TABLE alembic_version"))  # like a v1 create_all database
        settings = Settings(
            database_url=url,
            secret_key="test",
            db_init=mode,
            background_jobs=False,
            web_dist=str(tmp_path / "no-dist"),
            attachments_dir=str(tmp_path / "att"),
            vault_dir=str(tmp_path / f"vault-{mode}"),
            vault_watch=False,
        )
        with TestClient(create_app(settings)) as client:
            assert client.get("/api/health").json()["status"] == "ok"
        cols = {c["name"] for c in inspect(get_engine()).get_columns("projects")}
        assert "vault_remote" in cols, mode
        mcols = {c["name"] for c in inspect(get_engine()).get_columns("memberships")}
        assert {"scopes", "handle", "prefs"} <= mcols, mode


def test_v2_database_gets_the_final_round_migration(tmp_path: Path) -> None:
    """A v2 database (revision 0010, with content) upgrades to 0011 in both startup modes, with
    and without alembic_version (a create_all install), and keeps its rows."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    root = Path(__file__).resolve().parents[1]
    now = "2026-11-01 10:00:00.000000"
    for mode, drop_version in (("migrate", False), ("create_all", True), ("migrate", True)):
        name = f"v2-{mode}-{int(drop_version)}"
        url = f"sqlite:///{tmp_path / f'{name}.db'}"
        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "migrations"))
        cfg.set_main_option("sqlalchemy.url", url)
        cfg.attributes["configure_logger"] = False
        init_engine(url)
        command.upgrade(cfg, "0010")
        with get_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, name, password_hash, is_admin, created_at, "
                    "updated_at) VALUES ('u1', 'v2@example.org', 'V2 User', 'x', 1, :t, :t)"
                ),
                {"t": now},
            )
            conn.execute(
                text(
                    "INSERT INTO projects (id, slug, name, description, visibility, start_here, "
                    "created_at, updated_at, created_by_user_id, settings) VALUES ('p1', "
                    "'v2-project', 'V2 project', '', 'private', '', :t, :t, 'u1', '{}')"
                ),
                {"t": now},
            )
            conn.execute(
                text(
                    "INSERT INTO findings (id, project_id, title, body, status, created_at, "
                    "updated_at, created_by_user_id) VALUES ('f1', 'p1', 'A result', '', "
                    "'draft', :t, :t, 'u1')"
                ),
                {"t": now},
            )
            if drop_version:
                conn.execute(text("DROP TABLE alembic_version"))
        settings = Settings(
            database_url=url,
            secret_key="test",
            db_init=mode,
            background_jobs=False,
            web_dist=str(tmp_path / "no-dist"),
            attachments_dir=str(tmp_path / "att"),
            vault_dir=str(tmp_path / f"vault-{name}"),
            vault_watch=False,
        )
        with TestClient(create_app(settings)) as client:
            assert client.get("/api/health").json()["status"] == "ok"
        insp = inspect(get_engine())
        assert "disabled_at" in {c["name"] for c in insp.get_columns("users")}, name
        assert {"calendar_feeds", "presentations"} <= set(insp.get_table_names()), name
        with get_engine().connect() as conn:
            row = conn.execute(
                text("SELECT title, check_note, client_key FROM findings WHERE id = 'f1'")
            ).one()
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        assert tuple(row) == ("A result", "", None), name
        from alembic.script import ScriptDirectory

        assert version == ScriptDirectory.from_config(cfg).get_current_head(), name
