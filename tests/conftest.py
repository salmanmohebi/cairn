"""Shared pytest fixtures for every module.

Fixtures (all function-scoped, fresh temp SQLite DB per test):
  settings                      Settings for the test app (temp DB, temp attachments dir)
  app                           the FastAPI app
  client                        TestClient (keeps cookies: use login(client, user) to log in)
  anon_client                   a second TestClient that is never logged in
  new_client()                  factory: another independent TestClient
  db                            a SQLAlchemy Session on the test DB (commit yourself)
  make_user(email, name=None, password="password123", is_admin=False) -> User
  login(client, user, password="password123") -> client   (session cookie)
  make_project(owner, visibility="private", slug=None, name=None) -> Project  (owner is member)
  add_member(project, user, role="viewer") -> Membership
  make_agent_token(user, scopes=("read","write"), agent_name="claude-code", kind="claude-code")
      -> TokenHeaders: a dict {"Authorization": "Bearer cairn_..."} with .token, .agent_id, .user_id
  make_user_token(user, scopes=("read","write")) -> TokenHeaders (token without an agent)
  actor_for(user, agent=None) -> cairn.auth.Actor  (for calling services directly)

v2 (SPEC-V2):
  vault_dir                     Path of CAIRN_VAULT_DIR for this test (a fresh temp folder).
                                Watcher off, git off (tests call cairn.vault.ingest_path and
                                cairn.vault.flush_commits directly).
  vault_git                     turn git on for this test (skips when git is not installed);
                                returns the Settings. Works whatever the fixture order.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.app import create_app
from cairn.auth import FULL_SCOPES, Actor, create_api_token, hash_password
from cairn.config import Settings, set_settings
from cairn.db import SessionLocal
from cairn.events import record_event
from cairn.models.core import Agent, Membership, Project, User

# tests/e2e holds the opt-in end-to-end checks; they run with `make e2e`, not here.
collect_ignore = ["e2e"]

DEFAULT_PASSWORD = "password123"


@pytest.fixture(autouse=True)
def _private_cache(tmp_path_factory, monkeypatch) -> None:
    """The CLI's default outbox, Slurm counters and "running" files live in $XDG_CACHE_HOME:
    a temp folder in every test, never the real ~/.cache."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))


_HASH_CACHE: dict[str, str] = {}


def _hash(password: str) -> str:
    # argon2 is slow on purpose; tests reuse hashes.
    if password not in _HASH_CACHE:
        _HASH_CACHE[password] = hash_password(password)
    return _HASH_CACHE[password]


class TokenHeaders(dict):
    token: str
    agent_id: str | None
    user_id: str


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[Settings]:
    s = Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        secret_key="test",
        allow_signup=True,
        base_url="http://testserver",
        db_init="create_all",
        web_dist=str(tmp_path / "no-web-dist"),
        background_jobs=False,
        attachments_dir=str(tmp_path / "attachments"),
        max_attachment_mb=1,
        # v2: project folders in a temp dir; no watcher, no git, no GitHub sync, no e-mail
        vault_dir=str(tmp_path / "vault"),
        vault_watch=False,
        vault_git=False,
        vault_git_commit_seconds=0.0,
        github_sync_minutes=0,
        smtp_host="",
    )
    yield s
    set_settings(None)


@pytest.fixture
def vault_dir(settings: Settings) -> Path:
    return Path(settings.vault_dir)


@pytest.fixture
def vault_git(settings: Settings) -> Settings:
    """Turn git on for project folders in this test. The app reads settings at run time."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    settings.vault_git = True
    return settings


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def new_client(app) -> Iterator[Callable[[], TestClient]]:
    clients: list[TestClient] = []

    def make() -> TestClient:
        c = TestClient(app)
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.close()


@pytest.fixture
def anon_client(new_client) -> TestClient:
    return new_client()


@pytest.fixture
def db(app) -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def make_user(db: Session) -> Callable[..., User]:
    def make(
        email: str,
        name: str | None = None,
        password: str = DEFAULT_PASSWORD,
        is_admin: bool = False,
    ) -> User:
        user = User(
            email=email.lower(),
            name=name or email.split("@")[0].title(),
            password_hash=_hash(password),
            is_admin=is_admin,
        )
        db.add(user)
        db.commit()
        return user

    return make


@pytest.fixture
def login() -> Callable[..., TestClient]:
    def do(client: TestClient, user: User, password: str = DEFAULT_PASSWORD) -> TestClient:
        r = client.post("/api/auth/login", json={"email": user.email, "password": password})
        assert r.status_code == 200, r.text
        return client

    return do


@pytest.fixture
def actor_for() -> Callable[..., Actor]:
    def make(user: User, agent: Agent | None = None) -> Actor:
        return Actor(user=user, agent=agent, scopes=FULL_SCOPES)

    return make


@pytest.fixture
def make_project(db: Session) -> Callable[..., Project]:
    counter = {"n": 0}

    def make(
        owner: User, visibility: str = "private", slug: str | None = None, name: str | None = None
    ) -> Project:
        counter["n"] += 1
        slug = slug or f"proj-{counter['n']}"
        project = Project(
            slug=slug,
            name=name or f"Project {counter['n']}",
            visibility=visibility,
            created_by_user_id=owner.id,
        )
        db.add(project)
        db.flush()
        db.add(Membership(project_id=project.id, user_id=owner.id, role="owner"))
        record_event(
            db,
            project.id,
            Actor(user=owner, scopes=FULL_SCOPES),
            "project.created",
            "project",
            project.id,
            f'Created project "{project.name}"',
        )
        db.commit()
        return project

    return make


@pytest.fixture
def add_member(db: Session) -> Callable[..., Membership]:
    def add(project: Project, user: User, role: str = "viewer") -> Membership:
        m = Membership(project_id=project.id, user_id=user.id, role=role)
        db.add(m)
        db.commit()
        return m

    return add


def _token_headers(raw: str, user_id: str, agent_id: str | None) -> TokenHeaders:
    h = TokenHeaders({"Authorization": f"Bearer {raw}"})
    h.token, h.user_id, h.agent_id = raw, user_id, agent_id
    return h


@pytest.fixture
def make_agent_token(db: Session) -> Callable[..., TokenHeaders]:
    def make(
        user: User,
        scopes: tuple[str, ...] | list[str] = ("read", "write"),
        agent_name: str = "claude-code",
        kind: str = "claude-code",
    ) -> TokenHeaders:
        agent = db.scalar(
            select(Agent).where(Agent.owner_user_id == user.id, Agent.name == agent_name)
        )
        if agent is None:
            agent = Agent(owner_user_id=user.id, name=agent_name, kind=kind)
            db.add(agent)
            db.flush()
        _row, raw = create_api_token(db, user, f"{agent_name} token", list(scopes), agent=agent)
        db.commit()
        return _token_headers(raw, user.id, agent.id)

    return make


@pytest.fixture
def make_user_token(db: Session) -> Callable[..., TokenHeaders]:
    def make(user: User, scopes: tuple[str, ...] | list[str] = ("read", "write")) -> TokenHeaders:
        _row, raw = create_api_token(db, user, "cli token", list(scopes))
        db.commit()
        return _token_headers(raw, user.id, None)

    return make
