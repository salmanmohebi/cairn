"""Seed a fictional public demo project. Run: `uv run python -m cairn.demo` (or `make demo`).

Everything here is made up ("Alpine snow cover downscaling"). It never touches real project data.

How it works:
- Three fictional people (Demo User, Lena Novak, Tom Berger) and one agent (Lena's claude-code)
  are created directly in the database. Everything else is written through the real HTTP API
  (in-process, no server needed), so every write follows the normal rules: permission check,
  event, search index, notifications.
- The demo shows every module: data (locations, datasets, pointers, an issue with impact),
  log (steps, runs, results with figures), work (tasks, decisions, a meeting, docs, comments),
  literature (papers, suggestions), ideas and open questions (discussions), and comments,
  follows and notifications.
- v2 content: a paper submission with two reviewers and review points, a connected GitHub repo (fictional, served by an
  in-process fake, no network), margin comments and an open suggested edit on a doc, a free
  Markdown file in the project folder, a commenter and a guest with scopes, and a share link
  (its URL is printed at the end). The project folder (vault) is written while seeding.
- Pro round: the agent works in sessions (one per sitting, with wrap-up notes, on the Agents
  page); the Demo User has an agent too, whose proposals wait in "Waiting for you" (a proposed
  decision, a draft result, a suggested edit); a follow-up meeting; a negative result; three
  runs that differ only by seed (Compare); a running run and an agent working right now
  (Doing now); and a doc with live numbers from runs and results.
- Graph round (Connections): results that support or contradict ideas (one with a stance a
  person set by hand), evidence links an agent made (dashed until a person confirms them), a
  learning-rate sweep of five runs behind one result (a cluster), a decision that rests on a
  result (so the data issue makes it suspect), and loose ends on Home (ideas nobody tested, a
  run linked to nothing, a dataset no run used, a decision without evidence).
- At the end the history is spread over the last three weeks, so Home and the log look
  like real work. This rewrites the timestamps of this new demo project only, and rebuilds its
  hash chain (`verify_chain` stays ok). It never runs on a project that already has content.

Running it twice does not create duplicates: the content is only added to an empty demo project.
"""

from __future__ import annotations

import math
import random
import struct
import zlib
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import FULL_SCOPES, Actor, hash_password
from cairn.config import Settings, get_settings
from cairn.db import create_all, init_engine, session_scope

DEMO_EMAIL = "demo@example.org"
DEMO_PASSWORD = "demo-password"
DEMO_SLUG = "alpine-snow-demo"
DEMO_NAME = "Alpine snow cover downscaling (demo)"

# Fictional team members (their password is the same as the demo user's).
PEOPLE = [
    ("lena@example.org", "Lena Novak", "editor"),
    ("tom@example.org", "Tom Berger", "editor"),
    # v2: a commenter (reads, comments, votes; no edits) and a guest who sees only some parts
    ("sara@example.org", "Sara Keller", "commenter"),
    ("guest@example.org", "Gabi Guest", "guest"),
]
# what the guest may see (module L): the results, and comments on them
GUEST_SCOPES = ["results", "comment"]

# a fictional GitHub repo; the demo never calls the network (see _FakeGitHub)
DEMO_REPO = "example-lab/snow-model"

START_HERE = """\
Welcome! This is a **fictional demo project**. Nothing here is real data.

**Goal:** downscale daily snow cover over the Alps from a coarse (25 km) reanalysis to 1 km, using
a small U-Net trained against satellite snow maps.

**Where to start**
1. Read "Where we stand" below and the latest results in Experiments.
2. Look at the open ideas and questions in Ideas.
3. Check the data issues before you train anything (start with [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]]).
4. The pipeline is described in [[data-pipeline|Data pipeline]].
"""


# --------------------------------------------------------------------------- entry points


def seed(settings: Settings | None = None) -> dict[str, Any]:
    """Create (or complete) the demo project. Returns login info and what was done."""
    settings = settings or get_settings()
    from cairn.vault.engine import check_vault_dir

    check_vault_dir(settings)  # never in iCloud, Dropbox, OneDrive (SPEC-V2 S.5.16)
    _prepare_schema(settings)
    with session_scope(write=True) as db:
        users = _ensure_people(db)
        project_id, has_content = _ensure_project(db, users)
    info: dict[str, Any] = {
        "email": DEMO_EMAIL,
        "password": DEMO_PASSWORD,
        "project": DEMO_SLUG,
        "created": False,
    }
    if has_content:
        return info
    extra = _seed_content(settings)
    with session_scope(write=True) as db:
        # [[wikilinks]] in seeded bodies become mentions, as a rebuild of the folder makes them
        from cairn.models import Project
        from cairn.vault.reader import add_text_mentions

        add_text_mentions(db, db.get(Project, project_id))
    with session_scope(write=True) as db:
        # module P: "Where we stand" on Home (a summary and a note on the data)
        from cairn.models import Project

        _demo_status(db, db.get(Project, project_id))
    with session_scope(write=True) as db:
        _spread_history(db, project_id)
    with session_scope(write=True) as db:
        from cairn import agent_sessions

        agent_sessions.reindex(db, project_id)  # the sessions follow the new event times
    from cairn.vault import flush_commits

    flush_commits()  # the git commits of the project folder (debounced in the background)
    info["created"] = True
    info.update(extra)
    return info


def main() -> None:
    import logging

    for name in ("httpx", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)
    info = seed()
    state = "Created the demo content." if info["created"] else "The demo project already exists."
    print(state)
    print(f"Demo project: /p/{info['project']}")
    print(f"Log in as {info['email']} / {info['password']}")
    print(f"Other demo people: {', '.join(e for e, _n, _r in PEOPLE)} (same password)")
    if info.get("share_path"):
        base = (get_settings().base_url or "").rstrip("/")
        print(f"Share link (results, no account needed): {base}{info['share_path']}")


# --------------------------------------------------------------------------- setup (direct DB)


def _prepare_schema(settings: Settings) -> None:
    """Prepare the schema the same way the server does (CAIRN_DB_INIT)."""
    from cairn.app import init_database

    if settings.db_init == "none":
        init_engine(settings.database_url)
        create_all()
    else:
        init_database(settings)


def _ensure_people(db: Session) -> dict[str, Any]:
    from cairn.models.core import User

    out: dict[str, Any] = {}
    password_hash: str | None = None
    for email, name in [(DEMO_EMAIL, "Demo User")] + [(e, n) for e, n, _r in PEOPLE]:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            password_hash = password_hash or hash_password(DEMO_PASSWORD)
            first = db.scalar(select(User.id).limit(1)) is None
            user = User(email=email, name=name, password_hash=password_hash, is_admin=first)
            db.add(user)
            db.flush()
        out[email] = user
    return out


def _ensure_project(db: Session, users: dict[str, Any]) -> tuple[str, bool]:
    from cairn.events import record_event
    from cairn.models.core import Membership, Project
    from cairn.models.data import Dataset

    demo = users[DEMO_EMAIL]
    project = db.scalar(select(Project).where(Project.slug == DEMO_SLUG))
    if project is None:
        actor = Actor(user=demo, scopes=FULL_SCOPES)
        project = Project(
            slug=DEMO_SLUG,
            name=DEMO_NAME,
            description="A fictional example: downscaling Alpine snow cover from 25 km to 1 km.",
            visibility="public",
            start_here=START_HERE,
            created_by_user_id=demo.id,
        )
        db.add(project)
        db.flush()
        db.add(Membership(project_id=project.id, user_id=demo.id, role="owner"))
        record_event(
            db,
            project.id,
            actor,
            "project.created",
            "project",
            project.id,
            f'Created project "{DEMO_NAME}"',
        )
        search.index_entity(
            db,
            project.id,
            "project",
            project.id,
            project.name,
            f"{project.description}\n{START_HERE}",
        )
    for email, _name, role in PEOPLE:
        user = users[email]
        exists = db.scalar(
            select(Membership.id).where(
                Membership.project_id == project.id, Membership.user_id == user.id
            )
        )
        if exists is None:
            scopes = list(GUEST_SCOPES) if role == "guest" else []
            db.add(Membership(project_id=project.id, user_id=user.id, role=role, scopes=scopes))
    db.flush()
    has_content = (
        db.scalar(select(Dataset.id).where(Dataset.project_id == project.id).limit(1)) is not None
    )
    return project.id, has_content


# --------------------------------------------------------------------------- HTTP helpers


class DemoSeedError(RuntimeError):
    pass


class _As:
    """Calls the project API as one person (session cookie) or one agent (Bearer token)."""

    def __init__(self, client: Any, headers: dict[str, str] | None = None):
        self.c = client
        self.headers = headers or {}

    def _url(self, path: str) -> str:
        if path.startswith("/api/"):
            return path
        return f"/api/projects/{DEMO_SLUG}{path}"

    def _do(self, method: str, path: str, **kw: Any) -> Any:
        r = self.c.request(method, self._url(path), headers=self.headers, **kw)
        if r.status_code >= 400:
            raise DemoSeedError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    def get(self, path: str, **params: Any) -> Any:
        return self._do("GET", path, params=params)

    def post(self, path: str, body: dict[str, Any] | None = None, **params: Any) -> Any:
        return self._do("POST", path, json=body or {}, params=params)

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._do("PATCH", path, json=body)

    def upload(self, target_type: str, target_id: str, name: str, data: bytes, caption: str) -> Any:
        return self._do(
            "POST",
            "/attachments",
            files={"file": (name, data, "image/png")},
            data={"target_type": target_type, "target_id": target_id, "caption": caption},
        )

    # small conveniences
    def follow(self, ttype: str, tid: str) -> None:
        self.post("/follows", {"target_type": ttype, "target_id": tid})

    def comment(self, ttype: str, tid: str, body: str, **extra: Any) -> dict[str, Any]:
        return self.post(
            "/comments", {"target_type": ttype, "target_id": tid, "body": body, **extra}
        )


def _login(app: Any, email: str) -> _As:
    from fastapi.testclient import TestClient

    client = TestClient(app)
    r = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    if r.status_code != 200:
        raise DemoSeedError(f"Could not log in as {email}: {r.text[:200]}")
    return _As(client)


def _ref(ttype: str, tid: str) -> dict[str, str]:
    return {"type": ttype, "id": tid}


# --------------------------------------------------------------------------- the content


def _seed_content(settings: Settings) -> dict[str, Any]:
    """The demo's agents write much faster than the per-token agent limit allows (30 writes a
    minute): the limit is off while the seed runs."""
    from cairn import agent_safety as safety

    saved = safety.WRITE_LIMITS
    safety.WRITE_LIMITS = []
    try:
        return _seed_content_now(settings)
    finally:
        safety.WRITE_LIMITS = saved


def _seed_content_now(settings: Settings) -> dict[str, Any]:
    from fastapi.testclient import TestClient

    from cairn.app import create_app

    app = create_app(
        settings.model_copy(
            update={"background_jobs": False, "db_init": "none", "vault_watch": False}
        )
    )
    with TestClient(app):
        demo = _login(app, DEMO_EMAIL)
        lena = _login(app, "lena@example.org")
        tom = _login(app, "tom@example.org")
        sara = _login(app, "sara@example.org")
        guest = _login(app, "guest@example.org")
        created = lena.post(
            "/api/agents",
            {
                "name": "claude-code",
                "kind": "claude-code",
                "description": "Lena's coding agent. Runs the data jobs and the evaluations.",
                "create_token": True,
            },
        )
        agent_id = created["agent"]["id"]
        # New agent tokens can only log work (PLAN D6). The demo agent also edits and links
        # items, so Lena gives it a second token with full access.
        full = lena.post(
            "/api/tokens",
            {"name": "claude-code full", "agent_id": agent_id, "scopes": ["read", "write"]},
        )
        bot = _As(lena.c, {"Authorization": f"Bearer {full['token']}"})
        # pro round: the Demo User's own agent (log-work token) makes proposals for them
        codex = demo.post(
            "/api/agents",
            {
                "name": "codex",
                "kind": "codex",
                "description": "The Demo User's agent. Drafts results and proposes decisions.",
                "create_token": True,
            },
        )
        # like Lena's agent it also gets a full token (the REST routes of a log token are fewer
        # than its MCP tools); its decision still starts as "proposed"
        own_full = demo.post(
            "/api/tokens",
            {"name": "codex full", "agent_id": codex["agent"]["id"], "scopes": ["read", "write"]},
        )
        own = _As(demo.c, {"Authorization": f"Bearer {own_full['token']}"})
        story = _Story(demo, lena, tom, bot, agent_id, sara=sara, guest=guest)
        story.own_agent = own
        story.run()
        return {"share_path": story.share_path}


class _Story:
    """The demo, told in order. The order is also the order on the timeline."""

    def __init__(
        self,
        demo: _As,
        lena: _As,
        tom: _As,
        bot: _As,
        agent_id: str,
        sara: _As | None = None,
        guest: _As | None = None,
    ):
        self.demo, self.lena, self.tom, self.bot = demo, lena, tom, bot
        self.sara, self.guest = sara or tom, guest
        self.agent_id = agent_id
        self.bot_base = bot
        self.own_agent: _As | None = None
        self.ids: dict[str, Any] = {}
        self.share_path = ""
        me = demo.get("/api/me")["user"]
        self.demo_id = me["id"]
        self.lena_id = lena.get("/api/me")["user"]["id"]
        self.tom_id = tom.get("/api/me")["user"]["id"]

    def session(self, key: str, base: _As | None = None) -> _As:
        """The agent in one work session (D6): every write with this key is one session."""
        b = base or self.bot_base
        return _As(b.c, {**b.headers, "X-Cairn-Session": f"demo-{key}"})

    def wrap_up(self, key: str, note: str, base: _As | None = None) -> None:
        """The agent's wrap-up note of a session (the MCP tool wrap_up_session)."""
        from cairn import agent_sessions
        from cairn.mcp_server import run_tool

        b = base or self.bot_base
        token = b.headers["Authorization"].split(" ", 1)[1]
        with agent_sessions.use_hint(agent_sessions.Hint("api", f"demo-{key}")):
            run_tool("wrap_up_session", token, project=DEMO_SLUG, note=note)

    def run(self) -> None:
        self.welcome()
        self.bot = self.session("data")
        self.data()
        self.wrap_up(
            "data",
            "Mirrored the coarse fields and the satellite maps, cut the training tiles and added "
            "pointers. Open: the cloud flag in 2019-2021 looks wrong (check the spring months).",
        )
        self.bot = self.session("code")
        self.design_and_code()
        self.literature()
        self.bot = self.session("ideas")
        self.ideas()
        self.bot = self.session("train")
        self.training()
        # pro round, lane 1: seeds, a hand-set baseline, a killed run with its patch and output,
        # a run going on now and station data whose version changed since an evaluation
        from cairn import demo_experiments

        demo_experiments.seed(self)
        self.wrap_up(
            "train",
            "Trained and evaluated the U-Net baseline (val RMSE 0.212). The 2022 evaluation "
            "failed on a date format; a re-run is started. Please check the baseline numbers.",
        )
        self.issue()
        self.meeting()
        self.docs()
        self.tasks_and_decisions()
        self.brainstorm()
        self.bot = self.session("talk")
        self.discussions()
        self.bot = self.session("results")
        self.results()
        self.social()
        self.bot = self.bot_base
        # v2 (SPEC-V2)
        self.repo()
        self.doc_review()
        self.submission()
        self.files()
        self.sharing()
        # pro round
        self.pro_round()

    # ---------------------------------------------------------------- 1. welcome

    def welcome(self) -> None:
        t = self.demo.post(
            "/threads",
            {
                "title": "Welcome! How we work in this project",
                "category": "announcement",
                "pinned": True,
                "body": (
                    "Hi all, a few simple rules:\n\n"
                    "- **Share results early** in Experiments, even small ones.\n"
                    "- **Log the why**: every step and run says why it exists.\n"
                    "- **Data bugs are issues**, so we can see what they break.\n"
                    "- Agents are welcome. They log their work like everyone else.\n\n"
                    "Start with [[data-pipeline|Data pipeline]] and the open ideas."
                ),
            },
        )
        self.ids["welcome"] = t

    # ---------------------------------------------------------------- 2. data

    def data(self) -> None:
        lena, tom = self.lena, self.tom
        hpc = lena.post(
            "/locations",
            {
                "name": "hpc-scratch",
                "kind": "hpc",
                "root": "/scratch/snow-demo",
                "env_var": "SNOW_DEMO_ROOT",
                "access_note": "Ask Lena to add you to the snow-demo group.",
            },
        )
        bucket = lena.post(
            "/locations",
            {
                "name": "open-bucket",
                "kind": "s3",
                "root": "s3://example-open-data/alpine-snow",
                "access_note": "Public and read-only. No account needed.",
            },
        )
        coarse = lena.post(
            "/datasets",
            {
                "name": "Coarse reanalysis (25 km)",
                "slug": "coarse-reanalysis",
                "role": "input",
                "description": "Daily fields from a (fictional) 25 km reanalysis: snow depth, "
                "2 m temperature and precipitation.",
                "license": "CC-BY-4.0 (fictional)",
                "version": "v1",
                "card": {
                    "summary": "Daily coarse fields over the Alps, 2015-2022.",
                    "variables": [
                        {"name": "sd", "units": "m", "description": "snow depth"},
                        {"name": "t2m", "units": "K", "description": "2 m temperature"},
                        {"name": "tp", "units": "mm/day", "description": "precipitation"},
                    ],
                    "temporal_coverage": {"start": "2015-01-01", "end": "2022-12-31"},
                    "spatial_coverage": {"bbox": [5.0, 43.5, 16.5, 48.5], "crs": "EPSG:4326"},
                    "resolution": {"spatial": "25 km", "temporal": "1 day"},
                    "format": "zarr",
                    "size": "38 GB",
                    "keywords": ["reanalysis", "snow", "Alps"],
                    "known_limitations": "Valleys narrower than 25 km are not resolved.",
                },
            },
        )
        sat = tom.post(
            "/datasets",
            {
                "name": "Satellite snow maps (1 km)",
                "slug": "satellite-snow",
                "role": "target",
                "description": "Daily binary snow maps at 1 km (fictional product). "
                "Cloudy pixels have their own flag.",
                "license": "Open data (fictional)",
                "version": "2.1",
                "card": {
                    "summary": "Daily snow / no-snow maps at 1 km, with a cloud flag.",
                    "variables": [
                        {"name": "snow", "units": "0/1", "description": "snow cover"},
                        {"name": "cloud", "units": "0/1", "description": "cloud flag"},
                    ],
                    "temporal_coverage": {"start": "2015-01-01", "end": "2022-12-31"},
                    "spatial_coverage": {"bbox": [5.0, 43.5, 16.5, 48.5], "crs": "EPSG:4326"},
                    "resolution": {"spatial": "1 km", "temporal": "1 day"},
                    "format": "GeoTIFF",
                    "keywords": ["satellite", "snow cover"],
                    "known_limitations": "In spring, up to 40% of the pixels can be cloudy.",
                },
            },
        )
        tiles = self.bot.post(
            "/datasets",
            {
                "name": "Training tiles (256 px)",
                "slug": "training-tiles",
                "role": "derived",
                "description": "Pairs of coarse inputs and 1 km targets, cut into 256 x 256 tiles.",
                "card": {
                    "summary": "Training, validation and test tiles.",
                    "format": "zarr + parquet index",
                    "size": "12 GB",
                    "temporal_coverage": {"start": "2015-01-01", "end": "2021-12-31"},
                },
            },
        )
        self.ids.update(hpc=hpc, bucket=bucket, coarse=coarse, sat=sat, tiles=tiles)
        for src, dst in ((tiles, coarse), (tiles, sat)):
            self.bot.post(
                "/links",
                {
                    "src_type": "dataset",
                    "src_id": src["id"],
                    "rel": "derived_from",
                    "dst_type": "dataset",
                    "dst_id": dst["id"],
                },
            )
        pointers: list[dict[str, Any]] = []
        for owner, loc, lines in (
            (coarse, hpc, "reanalysis/coarse_25km.zarr zarr\nreanalysis/README.md file"),
            (sat, bucket, "snow_1km/2019/ dir\nsnow_1km/2020/ dir\nsnow_1km/2021/ dir"),
            (tiles, hpc, "tiles/train.zarr zarr\ntiles/val.zarr zarr\ntiles/index.parquet parquet"),
        ):
            res = lena.post(
                "/pointers/bulk",
                {
                    "owner_type": "dataset",
                    "owner_id": owner["id"],
                    "location_id": loc["id"],
                    "lines": lines,
                },
            )
            pointers += res["created"]
        results = []
        for p in pointers:
            status, meta = "ok", {"mtime": "2026-10-30T09:12:00Z"}
            if p["path"].endswith(".zarr"):
                meta |= {
                    "format": "zarr",
                    "zarr_format": 2,
                    "variables": {"sd": {"shape": [2922, 20, 46], "dtype": "float32"}},
                }
            if p["path"] == "snow_1km/2021/":
                status = "changed"
            if p["path"] == "tiles/val.zarr":
                status = "missing"
            results.append({"id": p["id"], "status": status, "meta": meta})
        self.bot.post("/pointers/check", {"results": results})
        # graph round: a dataset that no run uses yet (Home › Loose ends after two weeks)
        landcover = tom.post(
            "/datasets",
            {
                "name": "Land cover (100 m)",
                "slug": "land-cover",
                "role": "auxiliary",
                "description": "Forest and open land at 100 m (fictional). Forests hide snow "
                "from the satellite, so this could explain part of the error.",
                "license": "CC-BY-4.0 (fictional)",
                "version": "2020",
                "source_url": "https://example.org/land-cover-100m",
            },
        )
        self.ids["landcover"] = landcover
        self.tom.comment(
            "dataset",
            sat["id"],
            "Cloudy spring scenes: most days in the box 9.5-10.4 E, 46.2-46.9 N are more than "
            "half cloudy in March and April.",
        )

    # ---------------------------------------------------------------- 3. design and code

    def design_and_code(self) -> None:
        coarse, sat, tiles = self.ids["coarse"], self.ids["sat"], self.ids["tiles"]
        self.lena.post(
            "/steps",
            {
                "stage": "data",
                "title": "Download the coarse reanalysis for 2015-2022",
                "why": "We need the coarse fields as model inputs for the whole study period.",
                "how": "Daily means, three variables, cropped to the Alps.",
                "command": "python -m snowdemo.download --years 2015-2022",
                "outputs": [_ref("dataset", coarse["id"])],
            },
        )
        self.tom.post(
            "/steps",
            {
                "stage": "data",
                "title": "Mirror the satellite snow maps",
                "why": "The maps are our training target. A local copy makes training faster.",
                "how": "Synced the yearly folders to the open bucket.",
                "outputs": [_ref("dataset", sat["id"])],
            },
        )
        self.demo.post(
            "/steps",
            {
                "stage": "design",
                "title": "Choose the 1 km target grid",
                "why": "All inputs must be put on one grid before we cut tiles.",
                "how": "Compared three grids by area error and file size. EPSG:3035 at 1 km wins.",
            },
        )
        self.bot.post(
            "/steps",
            {
                "stage": "data",
                "title": "Cut 256 x 256 training tiles",
                "why": "The U-Net trains on fixed-size tiles. Tiles overlap by 32 px so the borders "
                "are seen twice.",
                "how": "Regrid the coarse fields, pair them with the snow maps, cut tiles, write "
                "an index.",
                "command": "python -m snowdemo.tiles --size 256 --overlap 32",
                "git_repo": "https://example.org/snow-demo.git",
                "git_commit": "4f9c2a1",
                "inputs": [_ref("dataset", coarse["id"]), _ref("dataset", sat["id"])],
                "outputs": [_ref("dataset", tiles["id"])],
            },
        )
        self.lena.post(
            "/steps",
            {
                "stage": "code",
                "title": "Implement the U-Net baseline",
                "why": "A simple, well-known model first, so later changes have something to beat.",
                "how": "4 levels, 32 base channels, upsampling by transposed convolutions.",
                "git_repo": "https://example.org/snow-demo.git",
                "git_commit": "9b13e70",
            },
        )

    # ---------------------------------------------------------------- 4. literature

    def literature(self) -> None:
        from cairn import metadata_fetch as mf
        from cairn.api.papers import create_paper, create_suggestion
        from cairn.models.core import Project, User
        from cairn.schemas.lit import PaperIn, SuggestionIn

        with session_scope(write=True) as db:
            project = db.scalar(select(Project).where(Project.slug == DEMO_SLUG))
            demo = db.get(User, self.demo_id)
            lena = db.get(User, self.lena_id)
            as_demo = Actor(user=demo, scopes=FULL_SCOPES)
            as_lena = Actor(user=lena, scopes=FULL_SCOPES)
            unet = create_paper(
                db,
                project,
                as_lena,
                PaperIn(
                    title="U-Net: Convolutional Networks for Biomedical Image Segmentation",
                    tags=["architecture", "segmentation"],
                    status="used",
                    why="Our baseline model. Its skip connections keep sharp snow lines.",
                ),
                mf.PaperMeta(
                    authors=["Olaf Ronneberger", "Philipp Fischer", "Thomas Brox"],
                    year=2015,
                    venue="MICCAI",
                    arxiv_id="1505.04597",
                    url="https://arxiv.org/abs/1505.04597",
                    abstract="(Short summary for the demo.) An encoder-decoder network with skip "
                    "connections that works well with little training data.",
                ),
            )
            create_paper(
                db,
                project,
                as_demo,
                PaperIn(
                    title="Image Super-Resolution Using Deep Convolutional Networks",
                    tags=["super-resolution"],
                    status="read",
                    why="Downscaling is close to super-resolution. Good ideas for the loss.",
                    notes="See how they compare with simple interpolation. We should do the same "
                    "in [[evaluation-plan|Evaluation plan]].",
                ),
                mf.PaperMeta(
                    authors=["Chao Dong", "Chen Change Loy", "Kaiming He", "Xiaoou Tang"],
                    year=2015,
                    arxiv_id="1501.00092",
                    url="https://arxiv.org/abs/1501.00092",
                    abstract="(Short summary for the demo.) A small CNN learns the mapping from "
                    "low- to high-resolution images end to end.",
                ),
            )
            self.ids["unet_paper"] = unet.id
        # The agent suggests two real, well-known papers; one is rejected later.
        from cairn import agent_sessions
        from cairn.models.core import Agent

        # the agent's suggestions belong to its "code" work session (D6)
        with (
            agent_sessions.use_hint(agent_sessions.Hint("api", "demo-code")),
            session_scope(write=True) as db,
        ):
            project = db.scalar(select(Project).where(Project.slug == DEMO_SLUG))
            lena = db.get(User, self.lena_id)
            agent = db.get(Agent, self.agent_id)
            as_bot = Actor(user=lena, agent=agent, scopes=FULL_SCOPES)
            res = create_suggestion(
                db,
                project,
                as_bot,
                SuggestionIn(
                    title="Deep Residual Learning for Image Recognition",
                    reason="Residual blocks could make a deeper U-Net train more stably.",
                    score=0.7,
                ),
                mf.PaperMeta(
                    authors=["Kaiming He", "Xiangyu Zhang", "Shaoqing Ren", "Jian Sun"],
                    year=2015,
                    arxiv_id="1512.03385",
                    url="https://arxiv.org/abs/1512.03385",
                ),
            )
            bn = create_suggestion(
                db,
                project,
                as_bot,
                SuggestionIn(
                    title="Batch Normalization: Accelerating Deep Network Training by Reducing "
                    "Internal Covariate Shift",
                    reason="Might help with the unstable first epochs.",
                    score=0.4,
                ),
                mf.PaperMeta(
                    authors=["Sergey Ioffe", "Christian Szegedy"],
                    year=2015,
                    arxiv_id="1502.03167",
                    url="https://arxiv.org/abs/1502.03167",
                ),
            )
            self.ids["resnet_suggestion"] = res.id
            self.ids["bn_suggestion"] = bn.id
        self.demo.post(
            f"/suggestions/{self.ids['bn_suggestion']}/reject",
            {"reason": "We already use group norm, which works better with small batches."},
        )

    # ---------------------------------------------------------------- 5. ideas

    def ideas(self) -> None:
        demo, lena, tom, bot = self.demo, self.lena, self.tom, self.bot
        elevation = tom.post(
            "/ideas",
            {
                "title": "Add elevation as an input channel",
                "body": "Give the model a 1 km elevation map next to the coarse fields.",
                "motivation": "Snow lines follow height. The coarse data cannot see valleys.",
                "hypothesis": "With elevation, RMSE above 2,000 m drops by at least 10%.",
                "expected_outcome": "Sharper snow lines in narrow valleys.",
                "effort": "s",
                "risk": "low",
                "status": "planned",
                "tags": ["model", "terrain"],
            },
        )
        demo.follow("idea", elevation["id"])
        gaps = demo.post(
            "/ideas",
            {
                "title": "Fill cloud gaps with the days before and after",
                "body": "Use the nearest clear days to guess the snow under clouds.",
                "motivation": "Clouds hide up to 40% of the pixels in spring.",
                "hypothesis": "A simple 5-day window fills most gaps with few errors.",
                "effort": "m",
                "risk": "medium",
                "status": "discussing",
                "tags": ["data", "clouds"],
            },
        )
        prob = lena.post(
            "/ideas",
            {
                "title": "Predict snow probability instead of a yes/no map",
                "body": "Train with a soft target and report calibrated probabilities.",
                "motivation": "Users want to know how sure the model is.",
                "tags": ["model"],
            },
        )
        synth = bot.post(
            "/ideas",
            {
                "title": "Pretrain on synthetic snow scenes",
                "body": "Make fake snow maps from elevation and temperature rules, pretrain on "
                "them, then fine-tune on real tiles.",
                "hypothesis": "Pretraining helps most in years with few clear days.",
                "effort": "l",
                "risk": "high",
                "tags": ["model", "pretraining"],
            },
        )
        # graph round: an idea the negative snow depth result contradicts later
        depth_idea = tom.post(
            "/ideas",
            {
                "title": "Feed the coarse snow depth as an extra channel",
                "body": "The coarse snow depth is already in the reanalysis. Give it to the model "
                "as a 5th input channel.",
                "hypothesis": "With snow depth as input, test RMSE drops below 0.175.",
                "effort": "s",
                "risk": "low",
                "status": "planned",
                "tags": ["model"],
            },
        )
        self.ids["depth_idea"] = depth_idea
        lena.post(
            "/ideas",
            {
                "title": "Use a 5-day window first, then try 11 days",
                "body": "Start small and see where the error starts to grow.",
                "parent": str(gaps["number"]),
                "tags": ["clouds"],
            },
        )
        for who, idea, value in (
            (demo, elevation, 1),
            (lena, elevation, 1),
            (bot, elevation, 1),
            (tom, gaps, 1),
            (lena, gaps, 1),
            (demo, prob, -1),
            (tom, prob, 1),
            (demo, synth, 1),
        ):
            who.post(f"/ideas/{idea['number']}/vote", {"value": value})
        lena.comment(
            "idea",
            elevation["id"],
            "Agree. We have a 1 km elevation map already, so this is cheap to try.",
        )
        bot.comment(
            "idea",
            elevation["id"],
            "**Critique (claude-code)**\n\n"
            "- *Strength:* cheap, and the hypothesis is easy to test.\n"
            "- *Risk:* the model may learn height alone and ignore the coarse snow depth.\n"
            "- *Suggestion:* also report RMSE per elevation band, not only the mean.",
        )
        tom.comment("idea", gaps["id"], "What do we do when the whole window is cloudy?")
        demo.comment(
            "idea",
            gaps["id"],
            "Then we keep it as missing. The loss already ignores missing pixels.",
        )
        demo.post(f"/ideas/{gaps['number']}/test", {"kind": "task", "priority": "high"})
        self.ids.update(elevation=elevation, gaps=gaps, prob=prob, synth=synth)

    # ---------------------------------------------------------------- 6. training

    def training(self) -> None:
        tiles = self.ids["tiles"]
        now = datetime.now(UTC)
        baseline = self.lena.post(
            "/runs",
            {
                "name": "unet-baseline",
                "group": "unet",
                "intent": "The reference model: plain U-Net on the coarse fields only.",
                "config": {
                    "model": {"name": "unet", "depth": 4, "width": 32},
                    "data": {"tile": 256, "train_years": "2015-2020", "test_year": 2021},
                    "optim": {"lr": 0.001, "epochs": 40, "batch": 16},
                },
                "model_summary": "U-Net, 7.8 M parameters",
                "status": "done",
                "started_at": (now - timedelta(hours=7)).isoformat(),
                "ended_at": (now - timedelta(hours=3)).isoformat(),
                "metrics": {"val_rmse": 0.212, "val_iou_snow": 0.81, "test_rmse": 0.219},
                "tracker_url": "https://example.org/tracker/unet-baseline",
                "inputs": [_ref("dataset", tiles["id"])],
                # a complete, reproducible trail (PLAN C4): code, environment, seed, compute
                "code": {
                    "repo": "https://github.com/example-lab/snow-demo",
                    "commit": "4f2c9e1a7b3d5e6f8091a2b3c4d5e6f708192a3b",
                    "branch": "main",
                    "dirty": False,
                },
                "environment": {
                    "python": "3.12.7",
                    "lockfile": {
                        "name": "uv.lock",
                        "sha256": "9b1e4c0f2a7d3e5b6c8a9f0e1d2c3b4a5f6e7d8c9b0a1f2e3d4c5b6a7f8e9d0c",
                    },
                    "container_image": "ghcr.io/example-lab/snow-demo:2026.11",
                    "cuda": "12.6",
                    "gpu": "NVIDIA A100 40GB",
                },
                "seed": 42,
                "compute": {"gpu_hours": 4.0, "nodes": 1, "wall_s": 14400},
            },
        )
        self.bot.post(
            "/steps",
            {
                "stage": "train",
                "title": "Train the U-Net baseline",
                "why": "First reference numbers for the paper.",
                "how": "40 epochs, early stopping on val RMSE. One GPU, about 4 hours.",
                "command": "python -m snowdemo.train +run=unet-baseline",
                "git_repo": "https://github.com/example-lab/snow-demo",
                "git_commit": "4f2c9e1a7b3d5e6f8091a2b3c4d5e6f708192a3b",
                "env": {"python": "3.12.7", "CUDA_VISIBLE_DEVICES": "0"},
                "run_id": baseline["id"],
                "inputs": [_ref("dataset", tiles["id"])],
                "outputs": [_ref("run", baseline["id"])],
                "exit_code": 0,
                "outcome": "Val RMSE 0.212 after 31 epochs (early stop). The loss curve is flat "
                "after epoch 25. These are the reference numbers for the paper.",
            },
        )
        self.bot.post(
            "/steps",
            {
                "stage": "eval",
                "title": "Evaluate the baseline on the 2021 test year",
                "why": "We need test numbers before we change anything.",
                "how": "RMSE and snow IoU per month and per elevation band.",
                "command": "python -m snowdemo.evaluate --run unet-baseline --year 2021",
                "inputs": [_ref("run", baseline["id"])],
                "exit_code": 0,
            },
        )
        cloudmask = self.tom.post(
            "/runs",
            {
                "name": "unet-cloudmask",
                "group": "unet",
                "intent": "Same as the baseline, but the cloud flag is an extra input and cloudy "
                "pixels are left out of the loss.",
                "config": {
                    "model": {"name": "unet", "depth": 4, "width": 32},
                    "data": {"tile": 256, "train_years": "2015-2020", "cloud_mask": True},
                    "optim": {"lr": 0.001, "epochs": 40, "batch": 16},
                },
                "model_summary": "U-Net, 7.8 M parameters, 4 input channels",
                "status": "done",
                "started_at": (now - timedelta(hours=5)).isoformat(),
                "ended_at": (now - timedelta(hours=1)).isoformat(),
                "metrics": {"val_rmse": 0.174, "val_iou_snow": 0.86, "test_rmse": 0.181},
                "compare_to": [baseline["id"]],
                "inputs": [_ref("dataset", tiles["id"])],
            },
        )
        self.tom.post(
            "/steps",
            {
                "stage": "train",
                "title": "Train with the cloud mask as input",
                "why": "Cloudy pixels were counted as no-snow. Masking them should remove a big "
                "error source.",
                "how": "Added the cloud flag as a 4th channel and masked the loss.",
                "run_id": cloudmask["id"],
                "inputs": [_ref("dataset", tiles["id"])],
                "outputs": [_ref("run", cloudmask["id"])],
                "exit_code": 0,
            },
        )
        self.lena.post(
            "/runs",
            {
                "name": "unet-large",
                "group": "unet",
                "intent": "Does a wider network help once the cloud mask is in?",
                "config": {"model": {"name": "unet", "depth": 5, "width": 64}},
                "status": "planned",
            },
        )
        self.bot.post(
            "/steps",
            {
                "stage": "eval",
                "title": "Evaluate on the 2022 hold-out year",
                "why": "A second test year shows if the gain is stable.",
                "how": "Same script as for 2021.",
                "command": "python -m snowdemo.evaluate --run unet-cloudmask --year 2022",
                "status": "failed",
                "exit_code": 1,
                "inputs": [_ref("run", cloudmask["id"])],
            },
        )
        self.bot.post(
            "/steps/start",
            {
                "stage": "eval",
                "title": "Re-run the 2022 evaluation with the fixed date parser",
                "why": "The first try failed on a date format in the 2022 files.",
                "command": "python -m snowdemo.evaluate --run unet-cloudmask --year 2022",
            },
        )
        self.ids.update(baseline=baseline, cloudmask=cloudmask)
        # graph round: a learning-rate sweep, five runs behind one result (a cluster)
        sweep = []
        for lr, rmse in (
            ("1e-4", 0.201),
            ("3e-4", 0.183),
            ("1e-3", 0.174),
            ("3e-3", 0.179),
            ("1e-2", 0.231),
        ):
            sweep.append(
                self.bot.post(
                    "/runs",
                    {
                        "name": f"unet-lr-{lr}",
                        "group": "lr-sweep",
                        "intent": "Which learning rate works best for the cloud-mask model?",
                        "config": {
                            "model": {"name": "unet", "depth": 4, "width": 32},
                            "data": {"tile": 256, "cloud_mask": True},
                            "optim": {"lr": float(lr), "epochs": 20, "batch": 16},
                        },
                        "status": "done",
                        "metrics": {"val_rmse": rmse},
                        "inputs": [_ref("dataset", self.ids["tiles"]["id"])],
                    },
                )
            )
        self.bot.post(
            "/findings",
            {
                "title": "A learning rate of 1e-3 is the best of five",
                "body": "Val RMSE after 20 epochs: 1e-4: 0.201, 3e-4: 0.183, **1e-3: 0.174**, "
                "3e-3: 0.179, 1e-2: 0.231 (did not converge). We keep 1e-3.",
                "stage": "train",
                "status": "draft",
                "evidence": [_ref("run", r["id"]) for r in sweep],
            },
        )

    # ---------------------------------------------------------------- 7. the data issue

    def issue(self) -> None:
        sat = self.ids["sat"]
        issue = self.tom.post(
            "/issues",
            {
                "title": "Cloudy pixels are stored as 'no snow' in the satellite maps",
                "body": "In the 2019-2021 files the cloud flag is set, but the snow value under the "
                "cloud is 0, not missing. Every model trained on these maps learns that clouds "
                "mean no snow. @Demo User can you check the spring months?",
                "kind": "data_bug",
                "severity": "high",
                "stage": "data",
                "assignee_user_id": self.demo_id,
                "affects": [_ref("dataset", sat["id"])],
            },
        )
        self.demo.follow("issue", issue["id"])
        self.lena.patch(
            f"/issues/{issue['number']}",
            {
                "status": "confirmed",
                "workaround": "Use the `cloud` band and treat cloudy pixels as missing. The "
                "unet-cloudmask run already does this.",
            },
        )
        self.ids["issue"] = issue

    # ---------------------------------------------------------------- 8. meeting

    def meeting(self) -> None:
        day = date.today() - timedelta(days=6)
        due = date.today() + timedelta(days=5)
        notes = f"""## Notes
- Cloud gaps explain most of the spring error (see [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]]).
- The cloud-mask run is clearly better than the baseline.
- Our agent suggested two new papers to look at.

## Action items
- [ ] Tom Berger: ask the data provider about the cloud flag by {due.isoformat()}
- [ ] Demo User: try elevation as an extra input channel
- [x] Lena Novak: share the RMSE plot in Results

## Decisions
Decision: Treat cloudy pixels as missing, never as no-snow.
"""
        m = self.lena.post(
            "/meetings",
            {
                "title": "Weekly sync",
                "date": day.isoformat(),
                "attendees": ["Demo User", "Lena Novak", "Tom Berger"],
                "notes": notes,
            },
        )
        self.lena.post(f"/meetings/{m['id']}/extract")
        self.ids["meeting"] = m

    # ---------------------------------------------------------------- 9. docs

    def docs(self) -> None:
        plan = self.tom.post(
            "/docs",
            {
                "title": "Evaluation plan",
                "kind": "report",
                "body": "# Evaluation plan\n\n"
                "- Test years: 2021 (main) and 2022 (hold-out).\n"
                "- Metrics: RMSE of snow fraction, IoU of snow / no-snow.\n"
                "- Always compare with bilinear interpolation and with [[unet-baseline]].\n"
                "- Report errors per month and per 500 m elevation band.\n",
            },
        )
        doc = self.demo.post(
            "/docs",
            {
                "title": "Data pipeline",
                "kind": "readme",
                "body": "# Data pipeline\n\n"
                "1. Download the coarse fields: [[coarse-reanalysis]].\n"
                "2. Mirror the [[satellite-snow|satellite snow maps]].\n"
                "3. Regrid everything to 1 km (EPSG:3035).\n"
                "4. Cut tiles: tiles are cut with a 32 px overlap and written to "
                "[[training-tiles]].\n\n"
                "## Known problems\n\n"
                "- Cloudy pixels: see [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]]. The fix is in [[unet-cloudmask]].\n\n"
                "## How we evaluate\n\nSee [[evaluation-plan|Evaluation plan]].\n",
                "message": "First version",
            },
        )
        self.tom.comment(
            "doc",
            doc["id"],
            "Why 32 px? With 256 px tiles, 16 px might be enough and saves space.",
            anchor={
                "quote": "tiles are cut with a 32 px overlap",
                "prefix": "4. Cut tiles: ",
                "suffix": " and written to",
            },
        )
        self.lena.comment(
            "doc",
            doc["id"],
            "Nice overview. I added the location names to the dataset pages.",
        )
        self.ids.update(doc=doc, plan=plan)

    # ---------------------------------------------------------------- 10. tasks and decisions

    def tasks_and_decisions(self) -> None:
        lena, demo, tom = self.lena, self.demo, self.tom
        lena.post(
            "/tasks",
            {
                "title": "Re-cut the tiles with cloudy pixels as missing",
                "body": "Fixes the training data for [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]].",
                "status": "doing",
                "priority": "high",
                "stage": "data",
                "labels": ["data"],
                "assignee_user_id": self.lena_id,
                "assignee_agent_id": self.agent_id,
            },
        )
        lena.post(
            "/tasks",
            {
                "title": "Compare with bilinear interpolation",
                "body": "The simplest baseline, as in [[evaluation-plan|Evaluation plan]].",
                "status": "todo",
                "stage": "eval",
                "labels": ["eval"],
                "assignee_user_id": self.demo_id,
            },
        )
        tom.post(
            "/tasks",
            {
                "title": "Check the licence of the satellite maps",
                "status": "review",
                "priority": "low",
                "labels": ["admin"],
                "assignee_user_id": self.tom_id,
            },
        )
        demo.post(
            "/tasks",
            {
                "title": "Write the evaluation section",
                "status": "backlog",
                "stage": "write",
                "labels": ["paper"],
            },
        )
        lena.post(
            "/tasks",
            {
                "title": "Set up the nightly pointer check",
                "body": "Run `cairn check --location hpc-scratch` every night.",
                "status": "done",
                "stage": "code",
                "labels": ["infra"],
                "assignee_user_id": self.lena_id,
            },
        )
        demo.post(
            "/decisions",
            {
                "title": "Use a 1 km grid in EPSG:3035 as the target",
                "context": "Inputs come on different grids. We need one target grid.",
                "decision": "All targets and outputs use the 1 km EPSG:3035 grid.",
                "alternatives": "- 500 m: four times the data, little gain.\n- Lat/lon grid: "
                "area changes with latitude.",
                "status": "accepted",
            },
        )
        lena.post(
            "/decisions",
            {
                "title": "Train on 2015-2020, test on 2021 and 2022",
                "context": "We need a fixed split before we compare models.",
                "decision": "Train 2015-2020, validate on a random 10% of the training days, "
                "test on 2021, hold out 2022.",
                "status": "accepted",
            },
        )

    # ---------------------------------------------------------------- 11. an idea from a meeting

    def brainstorm(self) -> None:
        self.demo.post(
            "/ideas",
            {
                "title": "Mask cloudy pixels everywhere",
                "body": "Mask clouds in the loss and give the cloud flag to the model as an input.",
                "motivation": "Clouds hide up to 40% of the snow maps in spring.",
                "tags": ["clouds"],
            },
        )

    # ---------------------------------------------------------------- 12. discussions

    def discussions(self) -> None:
        demo, lena, tom, bot = self.demo, self.lena, self.tom, self.bot
        grid = tom.post(
            "/threads",
            {
                "title": "Should we move the target grid to 500 m?",
                "category": "proposal",
                "body": "The satellite product also exists at 500 m. Finer maps would look much "
                "better in the paper figures. Costs: 4x the storage and slower training.",
            },
        )
        p1 = lena.post(
            f"/threads/{grid['number']}/posts",
            {"body": "Storage is fine, but training time would go from 4 h to about 16 h."},
        )
        p2 = demo.post(
            f"/threads/{grid['number']}/posts",
            {
                "body": "Let's stay at 1 km for this paper and try 500 m later as a follow-up. "
                "The 1 km grid is also what users asked for.",
                "parent_post_id": p1["id"],
            },
        )
        tom.post(f"/threads/{grid['number']}/posts", {"body": "OK, fair. Agreed."})
        demo.post(f"/threads/{grid['number']}/answer/{p2['id']}")
        demo.post(
            f"/threads/{grid['number']}/to-decision",
            {
                "title": "Keep the 1 km target grid for the first paper",
                "decision": "We keep 1 km. 500 m is a follow-up project.",
                "alternatives": "- 500 m now: 4x training time.",
            },
        )
        demo.follow("run", self.ids["cloudmask"]["id"])
        april = lena.post(
            "/threads",
            {
                "title": "Why does the RMSE jump in April?",
                "category": "question",
                "target_type": "run",
                "target_id": self.ids["cloudmask"]["id"],
                "body": "Even with the cloud mask, April is much worse than March and May. "
                "@Demo User you know the snow maps best: any idea?",
            },
        )
        demo.follow("thread", april["id"])
        bot.post(
            f"/threads/{april['number']}/posts",
            {
                "body": "I looked at the errors by elevation band. Most of the April error is "
                "between 1,500 and 2,200 m, where snow melts fast. Also, April has the most "
                "cloudy days (see [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]]). Plot: see the latest result.",
            },
        )
        tom.post(
            f"/threads/{april['number']}/posts",
            {
                "body": "So elevation as an input ([[0001-add-elevation-as-an-input-channel|#1]]) might help exactly there."
            },
        )
        self.ids.update(grid=grid, april=april)

    # ---------------------------------------------------------------- 13. results

    def results(self) -> None:
        baseline, cloudmask = self.ids["baseline"], self.ids["cloudmask"]
        main = self.lena.post(
            "/findings",
            {
                "title": "The cloud mask cuts test RMSE by 17%",
                "body": "Treating cloudy pixels as missing (and giving the flag to the model) "
                "brings the 2021 test RMSE from **0.219** to **0.181**.\n\n"
                "| run | val RMSE | test RMSE | snow IoU |\n|---|---|---|---|\n"
                "| unet-baseline | 0.212 | 0.219 | 0.81 |\n"
                "| unet-cloudmask | 0.174 | 0.181 | 0.86 |\n\n"
                "The gain is largest in spring, when clouds are common. Data bug: [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]].",
                "status": "published",
                "stage": "eval",
                "evidence": [_ref("run", baseline["id"]), _ref("run", cloudmask["id"])],
            },
        )
        self.lena.upload(
            "finding",
            main["id"],
            "rmse-by-month.png",
            _bar_chart_png(),
            "Test RMSE by month (Jan-Jun 2021). Grey: baseline. Teal: with cloud mask.",
        )
        elev = self.bot.post(
            "/findings",
            {
                "title": "Most remaining error is between 1,500 and 2,200 m",
                "body": "Error map of unet-cloudmask for April 2021 (darker = larger error). The "
                "error follows the melt line. Elevation as an input ([[0001-add-elevation-as-an-input-channel|#1]]) should help.",
                "status": "draft",
                "stage": "eval",
                "evidence": [_ref("run", cloudmask["id"])],
            },
        )
        self.bot.upload(
            "finding",
            elev["id"],
            "april-error-map.png",
            _error_map_png(),
            "Absolute error of unet-cloudmask, April 2021 (fictional data).",
        )
        coarse = self.tom.post(
            "/findings",
            {
                "title": "The coarse fields alone cannot place snow lines in narrow valleys",
                "body": "Valleys narrower than one coarse cell get the mean height of the cell, so "
                "the snow line is off by several hundred metres.",
                "status": "draft",
                "stage": "data",
                "evidence": [_ref("dataset", self.ids["coarse"]["id"])],
            },
        )
        # A result is checked by a teammate, never by its author (PLAN D5).
        coarse = self.lena.patch(
            f"/findings/{coarse['id']}",
            {"status": "checked", "check_note": "Compared 12 valley stations with the fields."},
        )
        # trust (pro round, lane 2): Tom checks the main result with tick boxes; then Lena edits
        # the text, so its chip says "Needs a new check: edited after check"
        self.tom.patch(
            f"/findings/{main['id']}",
            {
                "status": "checked",
                "check_note": "Reran the 2021 eval.",
                "check_items": ["data_version", "baseline", "numbers"],
            },
        )
        self.lena.patch(
            f"/findings/{main['id']}",
            {"body": main["body"] + "\n\nThe effect is smaller in June."},
        )
        # a draft claim whose number does not match its run (the run logs a snow IoU of 0.86):
        # the check card shows the mismatch before anyone shares it
        self.lena.post(
            "/findings",
            {
                "title": "The cloud mask reaches a snow IoU of 0.88",
                "body": "On the 2021 test tiles.",
                "status": "draft",
                "stage": "eval",
                "evidence": [_ref("run", cloudmask["id"])],
            },
        )
        self.ids.update(main_result=main, elev_result=elev, coarse_result=coarse)

    # ---------------------------------------------------------------- 14. social

    def social(self) -> None:
        demo, lena, tom, bot = self.demo, self.lena, self.tom, self.bot
        main = self.ids["main_result"]
        elev = self.ids["elev_result"]
        tom.comment(
            "finding",
            main["id"],
            "Great result. @Demo User should this go into the abstract?",
        )
        demo.comment("finding", main["id"], "Yes, with the per-month plot as figure 3.")
        tom.comment("finding", elev["id"], "Can we get the same map for March?")
        lena.post(
            f"/threads/{self.ids['april']['number']}/posts",
            {"body": "Thanks! I'll try elevation on the April tiles first."},
        )
        demo.follow("finding", main["id"])
        bot.post(
            "/steps",
            {
                "stage": "eval",
                "title": "Make the April error map",
                "why": "To see where the April error comes from (question in the April "
                "discussion).",
                "how": "Absolute error per pixel, mean over April 2021.",
                "inputs": [_ref("run", self.ids["cloudmask"]["id"])],
                "outputs": [_ref("finding", elev["id"])],
            },
        )

    # ---------------------------------------------------------------- 15. v2: GitHub repo

    def repo(self) -> None:
        """Connect a fictional GitHub repo. GitHub is an in-process fake: no network."""
        import httpx

        from cairn import github

        fake = _FakeGitHub()
        before = github.TRANSPORT
        github.TRANSPORT = httpx.MockTransport(fake.handler)
        try:
            self.lena.post(
                "/repos",
                {
                    "repo": DEMO_REPO,
                    "why": "The model code: data loaders, the U-Net and the evaluation scripts. "
                    "Steps that name a commit of this repo show a link to it.",
                },
            )
        finally:
            github.TRANSPORT = before
        # the cloud bug is tracked on GitHub too
        self.lena.post(
            "/links",
            {
                "src_type": "issue",
                "src_id": self.ids["issue"]["id"],
                "rel": "tracks",
                "dst_type": "github_issue",
                "dst_id": f"{DEMO_REPO}#1",
            },
        )

    # ---------------------------------------------------------------- 16. v2: comments in the margin

    def doc_review(self) -> None:
        """Margin comments and one open suggested edit on the evaluation plan (module N)."""
        plan = self.ids["plan"]
        self.sara.comment(
            "doc",
            plan["id"],
            "Should we also report the bias, not only the RMSE? A model can be good on RMSE and "
            "still melt snow too early.",
            anchor={
                "quote": "RMSE of snow fraction",
                "prefix": "Metrics: ",
                "suffix": ", IoU of snow",
            },
        )
        self.lena.comment(
            "doc",
            plan["id"],
            "Land cover matters too: forests hide snow from the satellite.",
            anchor={
                "quote": "Report errors per month and per 500 m elevation band.",
                "prefix": "",
                "suffix": "",
            },
            suggestion="Report errors per month, per 500 m elevation band and per land cover "
            "class (forest / open).",
        )

    # ---------------------------------------------------------------- 18. v2: paper submission

    def submission(self) -> None:
        """A submitted paper in rebuttal, with two reviewers and points in every state (O1)."""
        draft = self.demo.post(
            "/docs",
            {
                "title": "Paper draft",
                "kind": "paper",
                "body": "# Downscaling Alpine snow cover with a small U-Net\n\n"
                "## Abstract\n\nWe downscale daily snow cover from 25 km to 1 km. Treating "
                "cloudy pixels as missing cuts the test error by 17%.\n\n"
                "## Data\n\nSee [[data-pipeline|Data pipeline]].\n\n## Results\n\nSee [[evaluation-plan|Evaluation plan]].\n",
            },
        )
        sub = self.demo.post(
            "/submissions",
            {
                "title": "Downscaling Alpine snow cover with a small U-Net",
                "venue": "Workshop on Climate ML (fictional)",
                "track": "Short papers",
                "deadline": (date.today() + timedelta(days=6)).isoformat(),
                "status": "rebuttal",
                "paper_doc_id": draft["id"],
                "notes": "Rebuttal is due next week. One answer per point, short and friendly.",
                "repos": [DEMO_REPO],
            },
        )
        key = sub.get("slug") or sub["id"]
        points = [
            (
                "R1",
                "experiment",
                "How does the model do on years with very little snow?",
                "We added 2022, a year with little snow, as a hold-out test (RMSE 0.19).",
                "done",
            ),
            (
                "R1",
                "clarity",
                "Figure 3 is hard to read in black and white.",
                "We will use dashed lines for the baseline.",
                "drafted",
            ),
            ("R1", "related_work", "Please compare with other downscaling U-Nets.", "", "todo"),
            (
                "R2",
                "novelty",
                "The cloud mask idea is simple. Is it new?",
                "It is simple on purpose. We show that it matters, and we share the code.",
                "drafted",
            ),
            (
                "R2",
                "other",
                "Can you release the full 1 km maps for all years?",
                "The satellite license does not allow it. We release the code and the tiles index.",
                "wont_address",
            ),
        ]
        made = []
        for reviewer, category, quote, response, status in points:
            body: dict[str, Any] = {"reviewer": reviewer, "category": category, "quote": quote}
            if response:
                body["response"] = response
            body["status"] = status
            made.append(self.lena.post(f"/submissions/{key}/points", body))
        # "Make a task" for the open point
        todo = made[2]
        self.lena.post(
            f"/submissions/{key}/points/{todo['id']}/task",
            {"title": "Compare with other downscaling U-Nets (R1.3)"},
        )
        self.ids["submission"] = sub

    # ---------------------------------------------------------------- 19. v2: a free Markdown file

    def files(self) -> None:
        """A Markdown file that is not an item: it lives in the project folder only (module S)."""
        self.lena.c.request(
            "PUT",
            f"/api/projects/{DEMO_SLUG}/files/raw",
            json={
                "path": "notes/reading-group.md",
                "content": "# Reading group notes\n\n"
                "A free page in the project folder. Anyone can edit it here, in Obsidian or in "
                "any editor.\n\n"
                "## Next session\n\n"
                "- [ ] Read the U-Net paper again, section 3\n"
                "- [ ] Bring one figure you like\n\n"
                "Related: [[evaluation-plan|Evaluation plan]].\n",
                "message": "Add reading group notes",
            },
        ).raise_for_status()

    # ---------------------------------------------------------------- 20. v2: guests and share links

    def sharing(self) -> None:
        """The guest comments on a result; the owner shares the results with a link (module L)."""
        if self.guest is not None:
            self.guest.comment(
                "finding",
                self.ids["main_result"]["id"],
                "Thanks for sharing. Is the 17% the same for 2022?",
            )
        share = self.demo.post(
            "/shares",
            {
                "title": "Results for reviewers",
                "target": {"kind": "section", "section": "results"},
                "allow_comments": True,
            },
        )
        self.share_path = f"/s/{share['token']}"


def _pro_round(self: _Story) -> None:
    """Pro round content: a follow-up meeting, a negative result, three seeds of one run (Compare),
    a doc with live numbers, proposals of the Demo User's agent that wait for them, and an
    agent working right now (a running step and a running run)."""
    tiles = self.ids["tiles"]
    baseline, cloudmask = self.ids["baseline"], self.ids["cloudmask"]
    config = {
        "model": {"name": "unet", "depth": 4, "width": 32},
        "data": {"tile": 256, "train_years": "2015-2020", "cloud_mask": True},
        "optim": {"lr": 0.001, "epochs": 40, "batch": 16},
    }
    # the three seed runs of the cloud-mask model come from demo_experiments (group "unet")
    seeds = self.ids["seed_runs"]
    # a negative result (M5): it did not work, and that is worth keeping
    depth = self.tom.post(
        "/runs",
        {
            "name": "unet-snowdepth",
            "group": "unet",
            "intent": "Does the coarse snow depth as a 5th channel help?",
            "config": {**config, "data": {**config["data"], "snow_depth": True}},
            "status": "done",
            "metrics": {"val_rmse": 0.178, "test_rmse": 0.186, "val_iou_snow": 0.85},
            "inputs": [_ref("dataset", tiles["id"])],
            "compare_to": [cloudmask["id"]],
        },
    )
    negative = {
        "title": "The coarse snow depth channel does not help",
        "body": "With snow depth as a 5th input channel the test RMSE is 0.186, a bit worse "
        "than the cloud-mask run (0.181). We keep the model without it.",
        "stage": "eval",
        "status": "draft",
        "outcome": "negative",
        "evidence": [_ref("run", depth["id"]), _ref("run", cloudmask["id"])],
    }
    try:
        neg = self.tom.post("/findings", negative)
    except DemoSeedError:  # an older server without outcomes
        neg = self.tom.post("/findings", {k: v for k, v in negative.items() if k != "outcome"})
    self.lena.patch(
        f"/findings/{neg['id']}",
        {"status": "checked", "check_note": "Re-read both runs; the numbers match."},
    )
    # a follow-up meeting (M8): open items and "since last time" come from the last sync
    follow = {
        "title": "Weekly sync",
        "date": (date.today() - timedelta(days=1)).isoformat(),
        "attendees": ["Demo User", "Lena Novak", "Tom Berger"],
        "follow_up_of": self.ids["meeting"]["id"],
        "notes": "## Discussion\n- The three seeds agree: the cloud-mask gain is real.\n"
        "- The snow depth channel did not help; we keep the model without it.\n\n"
        "## Action items\n- [ ] Lena Novak: rerun the 2022 evaluation with the fixed parser\n",
    }
    try:
        self.lena.post("/meetings", follow)
    except DemoSeedError:
        follow.pop("follow_up_of")
        self.lena.post("/meetings", follow)
    # a doc with live numbers (D5): the table is filled from the runs when the doc is shown.
    # Only the fenced block: typed links like [[run:x#metric]] are broken links in Obsidian.
    self.lena.post(
        "/docs",
        {
            "title": "Results summary",
            "kind": "report",
            "body": "# Results summary\n\n"
            "The cloud mask is the main gain (see [[unet-cloudmask]]). The table below is live: "
            "it shows the cloud-mask run and its three seeds against the baseline.\n\n"
            "```cairn-runs\n"
            f"runs: {', '.join(r['id'] for r in [baseline, cloudmask, *seeds])}\n"
            "metric: test_rmse\n"
            f"baseline: run:{baseline['id']}\n```\n\n"
            "## What did not work\n\n"
            "The coarse snow depth as an extra channel (a negative result in Experiments).\n",
        },
    )
    # the Demo User's own agent: proposals wait for a person (D1), one session with a note
    own = self.own_agent
    if own is not None:
        codex = self.session("codex", own)
        codex.post(
            "/decisions",
            {
                "title": "Report RMSE per elevation band in the paper",
                "context": "Most of the remaining error is between 1,500 and 2,200 m.",
                "decision": "Add a table with RMSE per 500 m elevation band to the results.",
                "status": "proposed",
            },
        )
        codex.post(
            "/findings",
            {
                "title": "Three seeds agree within 0.005 test RMSE",
                "body": "The cloud-mask gain is stable: seeds 1, 2 and 3 give 0.181, 0.186 and "
                "0.183.",
                "stage": "eval",
                "status": "draft",
                "evidence": [_ref("run", r["id"]) for r in seeds],
            },
        )
        codex.comment(
            "doc",
            self.ids["doc"]["id"],
            "Say which overlap the tiles use now.",
            anchor={
                "quote": "tiles are cut with a 32 px overlap",
                "prefix": "4. Cut tiles: ",
                "suffix": " and written to",
            },
            suggestion="tiles are cut with a 16 px overlap",
        )
        self.wrap_up(
            "codex",
            "Compared the three seed runs and drafted a result. Proposed a decision on the "
            "elevation table and suggested a fix in the Data pipeline doc. All three wait for "
            "you.",
            own,
        )
    # graph round: stance, agent-made links, a sweep (cluster), a decision on a result. Before
    # "now", so the agent working right now stays the last thing that happened.
    self.connections()
    # an agent working right now (Doing now): it asks the Demo User to check its draft result,
    # then starts a run and its step
    now = self.session("now")
    now.post(
        f"/findings/{self.ids['elev_result']['id']}/request-check",
        {"user_ids": [self.demo_id], "note": "Can you check the error map against run 2?"},
    )
    run = now.post(
        "/runs",
        {
            "name": "unet-elevation",
            "group": "unet",
            "intent": "Elevation as an extra input channel (idea #1).",
            "config": {**config, "data": {**config["data"], "elevation": True}},
            "status": "running",
            "seed": 1,
            "started_at": datetime.now(UTC).isoformat(),
            "inputs": [_ref("dataset", tiles["id"])],
        },
    )
    # the run tests the elevation idea (so that idea is not a loose end)
    now.post(
        "/links",
        {
            "src_type": "run",
            "src_id": run["id"],
            "rel": "relates",
            "dst_type": "idea",
            "dst_id": self.ids["elevation"]["id"],
            "note": "tests this idea",
        },
    )
    now.post(
        "/steps/start",
        {
            "stage": "train",
            "title": "Train the U-Net with elevation as input",
            "why": "Most remaining error is between 1,500 and 2,200 m; elevation should help.",
            "command": "python -m snowdemo.train +run=unet-elevation",
            "run_id": run["id"],
            "inputs": [_ref("dataset", tiles["id"])],
        },
    )
    _pro_round_more(self)


def _pro_round_more(self: _Story) -> None:
    """Pro round, lanes 3 and 4: an agent waits for its person on a task, a proposal waits in
    "Waiting for you", a failed run of the Demo User reaches the Inbox, a rejected idea ("Has
    this been tried?" when someone types "focal loss"), a question answered in the margin, and a
    ticked line in the follow-up meeting."""
    bot = self.bot_base
    # a rejected idea: the "Has this been tried?" strip finds it
    focal = self.lena.post(
        "/ideas",
        {"title": "Use a focal loss for the snow masks", "body": "Snow is rare in summer tiles."},
    )
    try:
        self.lena.patch(f"/ideas/{focal['number']}", {"status": "rejected"})
    except DemoSeedError:
        self.lena.patch(f"/ideas/{focal['id']}", {"status": "rejected"})
    # a question in the margin of the Evaluation plan, answered and marked as the answer (P9)
    plan_id = self.ids["plan"]["id"]
    q = self.tom.comment("doc", plan_id, "Should we also report CRPS for the probability maps?")
    reply = self.lena.comment(
        "doc",
        plan_id,
        "Yes, CRPS for the probability model, RMSE for the rest.",
        parent_id=q["id"],
    )
    try:
        self.tom.post(f"/comments/{reply['id']}/answer", {})
    except DemoSeedError:  # an older server without answers
        pass
    # the follow-up meeting: one open item from last time is ticked (its task closes)
    meetings = self.lena.get("/meetings", limit=5).get("items", [])
    follow = next((m for m in meetings if m.get("follow_up_of_id") or m.get("follow_up_of")), None)
    if follow is not None:
        follow = self.lena.get(f"/meetings/{follow['id']}")
    if follow is not None and "- [ ] " in (follow.get("notes") or ""):
        try:
            self.lena.patch(
                f"/meetings/{follow['id']}",
                {"notes": follow["notes"].replace("- [ ] ", "- [x] ", 1)},
            )
        except DemoSeedError:
            pass
    # Lena's agent: a proposed decision that waits for a person (D1)
    bot.post(
        "/decisions",
        {
            "title": "Drop 2015 from training (cloud flag missing)",
            "decision": "Train on 2016-2020 only.",
            "status": "proposed",
        },
    )
    # a task the agent works on, where it waits for Lena (agent state "Waiting for you")
    t = self.lena.post(
        "/tasks",
        {
            "title": "Check the 2021 spring tiles",
            "status": "doing",
            "assignee_agent_id": self.agent_id,
        },
    )
    try:
        bot.post(
            f"/task-agent-state/{t['number']}",
            {"state": "waiting", "note": "Which cloud threshold?"},
        )
    except DemoSeedError:
        pass
    # the Demo User's quick test run failed: it reaches their Inbox ("run failed")
    r = self.demo.post(
        "/runs",
        {
            "name": "demo-quick-test",
            "intent": "A quick smoke test of the new data loader.",
            "status": "running",
        },
    )
    self.demo.patch(f"/runs/{r['id']}", {"status": "failed", "end_reason": "exit code 1"})


_Story.pro_round = _pro_round  # type: ignore[attr-defined]


def _connections_round(self: _Story) -> None:
    """Graph round (Connections panel, Loose ends, suspect badges): every mode of the panel has
    something real to show.

    - For and against (idea "Mask cloudy pixels everywhere"): the main result supports it, the
      three-seed result of the Demo User's agent supports it (an agent-made link: dashed), and a
      new negative result ("In June the cloud mask does not help") contradicts it. That June
      result also rests on the main result, and Lena sets its stance by hand to "informs" (it
      limits the claim, it does not contradict it).
    - A negative result that opposes an idea: the snow depth result vs. the idea "Feed the
      coarse snow depth as an extra channel" (written in the ideas part).
    - An agent-made evidence edge: Lena's agent links its error-map result to the elevation idea.
    - A cluster: the learning-rate sweep of five runs behind one agent result (How we got here;
      made in the training part, so it is old enough to be an unchecked agent result).
    - A decision that rests on a result: "Treat cloudy pixels as missing" -> the main result, so
      the open data issue #1 makes the decision suspect too (What depends on this).
    """
    main = self.ids["main_result"]
    cloudmask = self.ids["cloudmask"]
    bot = self.session("graph")

    def link(who: _As, src: tuple[str, str], rel: str, dst: tuple[str, str], note: str = "") -> Any:
        return who.post(
            "/links",
            {
                "src_type": src[0],
                "src_id": src[1],
                "rel": rel,
                "dst_type": dst[0],
                "dst_id": dst[1],
                "note": note,
            },
        )

    def stance(who: _As, link_row: Any, value: str) -> None:
        """Set a stance by hand (PATCH /links/{id}); an older server without stance skips it."""
        try:
            who.patch(f"/links/{link_row['id']}", {"stance": value})
        except DemoSeedError:
            pass

    ideas = {i["title"]: i for i in self.demo.get("/ideas", limit=50).get("items", [])}
    mask_idea = ideas.get("Mask cloudy pixels everywhere")
    elevation = self.ids["elevation"]

    # 1. For and against on "Mask cloudy pixels everywhere"
    if mask_idea is not None:
        link(self.lena, ("finding", main["id"]), "evidence", ("idea", mask_idea["id"]))
        seeds_result = next(
            (
                f
                for f in self.demo.get("/findings", limit=50).get("items", [])
                if f["title"].startswith("Three seeds agree")
            ),
            None,
        )
        if seeds_result is not None and self.own_agent is not None:
            codex = self.session("codex", self.own_agent)
            link(codex, ("finding", seeds_result["id"]), "evidence", ("idea", mask_idea["id"]))
    june = self.tom.post(
        "/findings",
        {
            "title": "In June the cloud mask does not help",
            "body": "In June 2021 the test RMSE with the cloud mask is 0.093, the baseline has "
            "0.091. June has few clouds, so there is little to mask.",
            "stage": "eval",
            "status": "draft",
            "outcome": "negative",
            "evidence": [_ref("run", cloudmask["id"]), _ref("run", self.ids["baseline"]["id"])],
        },
    )
    self.lena.patch(
        f"/findings/{june['id']}",
        {"status": "checked", "check_note": "Same months, same tiles; the numbers match."},
    )
    if mask_idea is not None:
        link(self.tom, ("finding", june["id"]), "evidence", ("idea", mask_idea["id"]))
    # the June result rests on the main result and limits it: a person sets "informs"
    on_main = link(self.tom, ("finding", june["id"]), "evidence", ("finding", main["id"]))
    stance(self.lena, on_main, "informs")

    # 2. a negative result that opposes an idea
    depth_idea = self.ids["depth_idea"]
    negative = next(
        (
            f
            for f in self.demo.get("/findings", limit=50, outcome="negative").get("items", [])
            if f["title"].startswith("The coarse snow depth")
        ),
        None,
    )
    if negative is not None:
        link(self.tom, ("finding", negative["id"]), "evidence", ("idea", depth_idea["id"]))

    # 3. an agent-made evidence edge (dashed until a person confirms it)
    link(bot, ("finding", self.ids["elev_result"]["id"]), "evidence", ("idea", elevation["id"]))

    self.wrap_up(
        "graph",
        "Linked my April error map to the elevation idea as evidence. Please confirm the link.",
    )

    # 5. a decision that rests on a result, and a decision that rests on a design step
    decisions = {d["title"]: d for d in self.demo.get("/decisions", limit=50).get("items", [])}
    cloudy = next((d for t, d in decisions.items() if t.startswith("Treat cloudy pixels")), None)
    if cloudy is not None:
        link(self.lena, ("decision", cloudy["id"]), "evidence", ("finding", main["id"]))
    grid = decisions.get("Use a 1 km grid in EPSG:3035 as the target")
    grid_step = next(
        (
            st
            for st in self.demo.get("/steps", limit=100).get("items", [])
            if st["title"] == "Choose the 1 km target grid"
        ),
        None,
    )
    if grid is not None and grid_step is not None:
        link(self.demo, ("decision", grid["id"]), "evidence", ("step", grid_step["id"]))


_Story.connections = _connections_round  # type: ignore[attr-defined]


class _FakeGitHub:
    """A tiny, fictional GitHub for the demo seed (httpx.MockTransport handler). Nothing here is
    real; the demo never calls the network."""

    def __init__(self) -> None:
        now = datetime.now(UTC).replace(microsecond=0)

        def ts(days: float) -> str:
            return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def item(
            n: int,
            title: str,
            days: float,
            state: str = "open",
            pr: bool = False,
            labels: tuple[str, ...] = (),
            body: str = "",
        ) -> dict[str, Any]:
            raw: dict[str, Any] = {
                "number": n,
                "title": title,
                "state": state,
                "labels": [{"name": x} for x in labels],
                "assignees": [{"login": "lena-example"}],
                "user": {"login": "tom-example"},
                "body": body,
                "comments": n % 3,
                "html_url": f"https://github.com/{DEMO_REPO}/{'pull' if pr else 'issues'}/{n}",
                "created_at": ts(days + 2),
                "updated_at": ts(days),
                "closed_at": ts(days) if state == "closed" else None,
            }
            if pr:
                raw["pull_request"] = {"merged_at": ts(days) if state == "closed" else None}
            return raw

        self.meta = {
            "owner": {"login": "example-lab"},
            "name": "snow-model",
            "description": "A small snow downscaling model (fictional demo repo)",
            "private": False,
            "html_url": f"https://github.com/{DEMO_REPO}",
            "default_branch": "main",
            "stargazers_count": 4,
            "open_issues_count": 3,
        }
        self.issues = [
            item(5, "Speed up the tile loader", 1, pr=True),
            item(4, "Add the cloud flag as an input channel", 3, state="closed", pr=True),
            item(3, "Elevation input for the U-Net", 2, labels=("idea",)),
            item(2, "README: how to run the evaluation", 6, state="closed", labels=("docs",)),
            item(
                1,
                "Cloudy pixels are labeled as no snow",
                4,
                labels=("bug", "data"),
                body="Cloudy pixels in the snow maps get the value 0 (no snow). See the Cairn "
                "issue for the impact.",
            ),
        ]

        def commit(sha: str, message: str, who: str, days: float) -> dict[str, Any]:
            return {
                "sha": sha,
                "html_url": f"https://github.com/{DEMO_REPO}/commit/{sha}",
                "author": {"login": who.lower() + "-example"},
                "commit": {"message": message, "author": {"name": who, "date": ts(days)}},
            }

        self.commits = [
            commit("7d02be4" + "0" * 33, "Add the cloud flag channel", "Lena", 3),
            commit("9b13e70" + "1" * 33, "U-Net baseline: 4 levels, 32 channels", "Lena", 9),
            commit("4f9c2a1" + "2" * 33, "Tile cutter with 32 px overlap", "Tom", 11),
        ]
        self.readme = (
            "# snow-model\n\nA small U-Net that downscales daily snow cover from 25 km to 1 km.\n\n"
            "This is a **fictional** repo for the Cairn demo.\n\n"
            "```bash\npython -m snowdemo.train --config configs/unet.yaml\n```\n"
        )
        self.releases = [
            {
                "tag_name": "v0.1",
                "name": "Baseline",
                "html_url": f"https://github.com/{DEMO_REPO}/releases/v0.1",
                "published_at": ts(8),
            }
        ]

    def handler(self, request: Any) -> Any:
        import json

        import httpx

        parts = request.url.path.strip("/").split("/")
        if parts[:3] != ["repos", "example-lab", "snow-model"]:
            return httpx.Response(404, json={"message": "Not Found"})
        rest = parts[3:]
        if not rest:
            data: Any = self.meta
        elif rest == ["issues"]:
            data = self.issues if request.url.params.get("page", "1") == "1" else []
        elif rest == ["commits"]:
            data = self.commits
        elif rest == ["readme"]:
            return httpx.Response(200, text=self.readme)
        elif rest == ["releases"]:
            data = self.releases
        else:
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(
            200, content=json.dumps(data), headers={"content-type": "application/json"}
        )


# --------------------------------------------------------------------------- history


def _demo_status(db: Session, project: Any) -> None:
    """status.md for "Where we stand" on Home: a summary, a note on the data and the metric
    that ranks the runs."""
    from cairn.auth import FULL_SCOPES, Actor
    from cairn.models import Membership, User
    from cairn.status import ConfigIn, build_status, set_config, set_text

    owner = db.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.project_id == project.id, Membership.role == "owner")
        .limit(1)
    )
    if owner is None:
        return
    actor = Actor(user=owner, scopes=FULL_SCOPES)
    set_text(
        db,
        project,
        actor,
        "summary",
        "The U-Net with snow masks is the best model so far. The data for the first paper is "
        "final; the open question is the loss for rare heavy-snow days.",
    )
    set_text(db, project, actor, "data", "Station data is used only to check the results.")
    st = build_status(db, project, actor)
    if st.models.metric:
        set_config(db, project, actor, ConfigIn(metric=st.models.metric))


def _spread_history(db: Session, project_id: str, days: int = 21) -> None:
    """Spread the demo's events over the last `days` days (work hours), keep their order, then set
    the rows' created/updated times from their events and rebuild the hash chain."""
    from cairn import entities
    from cairn.events import compute_hash
    from cairn.models.core import Event, Notification, Project
    from cairn.models.data import Pointer
    from cairn.models.log import Run, Step
    from cairn.models.talk import Post, Thread

    events = list(
        db.scalars(select(Event).where(Event.project_id == project_id).order_by(Event.seq))
    )
    if not events:
        return
    rnd = random.Random(7)
    now = datetime.now(UTC).replace(microsecond=0)
    n = len(events)
    recent = min(14, max(1, n // 10))  # the last few events happen "now" (Active now)
    older = n - recent
    start_day = (now - timedelta(days=days)).replace(hour=8, minute=30, second=0)
    work_days = [start_day + timedelta(days=d) for d in range(days)]
    work_days = [d for d in work_days if d.weekday() < 5] or work_days
    stamps: list[datetime] = []
    for i in range(older):
        day = work_days[min(len(work_days) - 1, i * len(work_days) // max(older, 1))]
        stamps.append(day + timedelta(minutes=rnd.randint(0, 9 * 60)))
    for i in range(recent):
        stamps.append(
            now - timedelta(minutes=2 * (recent - i)) + timedelta(seconds=rnd.randint(0, 50))
        )
    stamps.sort()
    # an agent session is one sitting: its events (and what happened between them) fit in
    # about 90 minutes, not two weeks (D6)
    spans: dict[str, list[int]] = {}
    for i, ev in enumerate(events):
        sid = (ev.payload or {}).get("session")
        if sid:
            spans.setdefault(sid, [i, i])[1] = i
    for first, last in sorted(spans.values()):
        # a short sitting only: never squeeze a long stretch of the story into one hour
        if last > first and first < older and last - first <= 40:
            step = min(timedelta(minutes=90) / (last - first), timedelta(minutes=6))
            for j in range(first + 1, last + 1):
                stamps[j] = stamps[first] + step * (j - first)
    for i in range(1, n):  # strictly increasing, never in the future
        if stamps[i] <= stamps[i - 1]:
            stamps[i] = stamps[i - 1] + timedelta(seconds=7)
    stamps = [min(s, now - timedelta(seconds=10 * (n - i))) for i, s in enumerate(stamps)]

    prev = ""
    first: dict[tuple[str, str], datetime] = {}
    last: dict[tuple[str, str], datetime] = {}
    for ev, ts in zip(events, stamps, strict=True):
        ev.ts = ts
        ev.prev_hash = prev
        ev.hash = compute_hash(prev, ev)
        prev = ev.hash
        key = (ev.entity_type, ev.entity_id)
        first.setdefault(key, ts)
        last[key] = ts
        thread_id = (ev.payload or {}).get("thread_id")
        if thread_id:
            last[("thread", thread_id)] = ts
        for sid in (ev.payload or {}).get("suggestion_ids") or []:  # radar results
            first.setdefault(("suggestion", sid), ts)
            last[("suggestion", sid)] = ts
    db.flush()

    end = stamps[-1]
    for etype, kind in entities.REGISTRY.items():
        model = kind.model
        if model is Project:
            continue
        rows = db.execute(select(model.id).where(model.project_id == project_id)).all()
        for (rid,) in rows:
            created = first.get((etype, rid))
            if created is None:
                continue
            db.execute(
                update(model)
                .where(model.id == rid)
                .values(created_at=created, updated_at=last.get((etype, rid), created))
            )
    # rows without their own events: posts (first post of a thread), pointers
    for post in db.scalars(select(Post).where(Post.project_id == project_id)):
        if (("post", post.id)) not in first:
            ts = first.get(("thread", post.thread_id), end)
            db.execute(update(Post).where(Post.id == post.id).values(created_at=ts, updated_at=ts))
    for ptr in db.scalars(select(Pointer).where(Pointer.project_id == project_id)):
        if ("pointer", ptr.id) not in first:
            ts = first.get((ptr.owner_type, ptr.owner_id), end)
            db.execute(
                update(Pointer)
                .where(Pointer.id == ptr.id)
                .values(created_at=ts, updated_at=last.get(("dataset", ptr.owner_id), ts))
            )
    for th in db.scalars(select(Thread).where(Thread.project_id == project_id)):
        ts = last.get(("thread", th.id))
        if ts is not None:
            db.execute(update(Thread).where(Thread.id == th.id).values(last_activity_at=ts))
    # a decision accepted when it was made got today's date: move it with its history
    from cairn.models.tasks import Decision

    for d in db.scalars(select(Decision).where(Decision.project_id == project_id)):
        created = first.get(("decision", d.id))
        if created is not None and d.decided_on is not None and d.decided_on > created.date():
            db.execute(
                update(Decision).where(Decision.id == d.id).values(decided_on=created.date())
            )
    for model in (Step, Run):
        for row in db.scalars(select(model).where(model.project_id == project_id)):
            created = first.get(("step" if model is Step else "run", row.id))
            if created is None:
                continue
            values: dict[str, Any] = {}
            if row.status == "running":
                # still running: it started a little while ago and gave a sign of life just now,
                # so Doing now shows "running for 25 min", not "12 days" or "Lost?"
                start = now - timedelta(minutes=25 + rnd.randint(0, 20))
                values = {
                    "started_at": start.replace(second=0),
                    "updated_at": now - timedelta(minutes=3),
                }
            elif row.started_at and row.ended_at:
                values = {
                    "ended_at": created,
                    "started_at": created - (row.ended_at - row.started_at),
                }
            elif row.started_at:
                values = {"started_at": created}
            if values:
                db.execute(update(model).where(model.id == row.id).values(**values))
    # a check happened when its event happened ("checked by Tom 3 days ago", not "1 minute ago")
    from cairn.models.log import Finding

    checked_at: dict[str, datetime] = {}
    for ev in events:
        if ev.kind == "finding.checked":
            checked_at[ev.entity_id] = ev.ts
    for fid, ts in checked_at.items():
        db.execute(
            update(Finding)
            .where(Finding.id == fid, Finding.checked_at.is_not(None))
            .values(checked_at=ts)
        )
    by_event = {ev.id: ev.ts for ev in events}
    for note in db.scalars(select(Notification).where(Notification.project_id == project_id)):
        ts = by_event.get(note.event_id)
        if ts is None:
            continue
        read = ts + timedelta(hours=1) if ts < now - timedelta(days=2) else None
        db.execute(
            update(Notification)
            .where(Notification.id == note.id)
            .values(created_at=ts, updated_at=ts, read_at=read)
        )
    project = db.get(Project, project_id)
    if project is not None:
        db.execute(
            update(Project)
            .where(Project.id == project_id)
            .values(created_at=stamps[0], updated_at=end)
        )
        # the made-up times go into the event log of the project folder too
        from cairn.vault import engine as vault_engine

        db.flush()
        vault_engine.replace_events_file(db, project)


# --------------------------------------------------------------------------- figures (stdlib PNG)


def _png(width: int, height: int, rgb: bytearray) -> bytes:
    """Encode an RGB buffer (width * height * 3 bytes) as PNG with the standard library."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    stride = width * 3
    raw = b"".join(b"\x00" + bytes(rgb[y * stride : (y + 1) * stride]) for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


class _Canvas:
    def __init__(self, width: int, height: int, bg: tuple[int, int, int] = (255, 255, 255)):
        self.w, self.h = width, height
        self.px = bytearray(bytes(bg) * (width * height))

    def rect(self, x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int]) -> None:
        x0, x1 = max(0, min(x0, x1)), min(self.w, max(x0, x1))
        y0, y1 = max(0, min(y0, y1)), min(self.h, max(y0, y1))
        row = bytes(color) * (x1 - x0)
        for y in range(y0, y1):
            i = (y * self.w + x0) * 3
            self.px[i : i + len(row)] = row

    def png(self) -> bytes:
        return _png(self.w, self.h, self.px)


def _bar_chart_png() -> bytes:
    """Grouped bars: test RMSE by month for two runs (fictional numbers)."""
    base = [0.15, 0.17, 0.21, 0.29, 0.26, 0.18]
    mask = [0.14, 0.15, 0.17, 0.21, 0.20, 0.15]
    w, h, left, bottom, top = 560, 320, 50, 280, 30
    c = _Canvas(w, h)
    scale = (bottom - top) / 0.32
    for v in (0.1, 0.2, 0.3):
        y = int(bottom - v * scale)
        c.rect(left, y, w - 20, y + 1, (229, 231, 235))
    c.rect(left, top, left + 2, bottom, (156, 163, 175))
    c.rect(left, bottom, w - 20, bottom + 2, (156, 163, 175))
    group = (w - 20 - left) // len(base)
    for i, (b, m) in enumerate(zip(base, mask, strict=True)):
        x = left + i * group + 14
        c.rect(x, int(bottom - b * scale), x + 26, bottom, (100, 116, 139))
        c.rect(x + 30, int(bottom - m * scale), x + 56, bottom, (13, 148, 136))
    c.rect(w - 150, 12, w - 136, 26, (100, 116, 139))
    c.rect(w - 80, 12, w - 66, 26, (13, 148, 136))
    return c.png()


def _error_map_png() -> bytes:
    """A smooth, made-up error field over fake terrain (darker red = larger error)."""
    w, h = 420, 280
    c = _Canvas(w, h)
    for y in range(h):
        for x in range(w):
            terrain = (
                math.sin(x / 37.0) * math.cos(y / 29.0)
                + 0.6 * math.sin((x + 2 * y) / 53.0)
                + 0.3 * math.cos((x - y) / 17.0)
            )
            band = math.exp(-((terrain - 0.35) ** 2) / 0.08)  # the "melt line"
            e = max(0.0, min(1.0, 0.15 + 0.85 * band))
            r = int(255 - 70 * e)
            g = int(250 - 200 * e)
            b = int(245 - 210 * e)
            i = (y * w + x) * 3
            c.px[i : i + 3] = bytes((r, g, b))
    return c.png()


if __name__ == "__main__":
    main()
