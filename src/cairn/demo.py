"""Seed a small, fictional public demo project. Run: `uv run python -m cairn.demo`.

Everything here is made up. It never touches real project data. Running it twice does not create
duplicates. Modules add richer demo content later (through the integrator).
"""

from __future__ import annotations

from sqlalchemy import select

from cairn import search
from cairn.auth import FULL_SCOPES, Actor, hash_password
from cairn.config import get_settings
from cairn.db import create_all, init_engine, session_scope
from cairn.events import record_event
from cairn.models.core import Membership, Project, User

DEMO_EMAIL = "demo@example.org"
DEMO_PASSWORD = "demo-password"
DEMO_SLUG = "alpine-snow-demo"
DEMO_NAME = "Alpine snow cover downscaling (demo)"

START_HERE = """\
Welcome! This is a **fictional demo project**. Nothing here is real data.

**Goal:** downscale daily snow cover over the Alps from a coarse (25 km) reanalysis to 1 km, using
a small U-Net trained against satellite snow maps.

**Where to start**
1. Read the latest results on the Home feed.
2. Look at the open ideas and discussions.
3. Check the data issues before you train anything.
"""


def seed() -> dict[str, str]:
    settings = get_settings()
    init_engine(settings.database_url)
    create_all()
    with session_scope(write=True) as db:
        user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
        if user is None:
            first = db.scalar(select(User.id).limit(1)) is None
            user = User(
                email=DEMO_EMAIL,
                name="Demo User",
                password_hash=hash_password(DEMO_PASSWORD),
                is_admin=first,
            )
            db.add(user)
            db.flush()
        project = db.scalar(select(Project).where(Project.slug == DEMO_SLUG))
        if project is None:
            actor = Actor(user=user, scopes=FULL_SCOPES)
            project = Project(
                slug=DEMO_SLUG,
                name=DEMO_NAME,
                description="A fictional example: downscaling Alpine snow cover from 25 km to 1 km.",
                visibility="public",
                start_here=START_HERE,
                created_by_user_id=user.id,
            )
            db.add(project)
            db.flush()
            db.add(Membership(project_id=project.id, user_id=user.id, role="owner"))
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
        return {"email": DEMO_EMAIL, "password": DEMO_PASSWORD, "project": project.slug}


def main() -> None:
    info = seed()
    print(f"Demo project: /p/{info['project']}")
    print(f"Log in as {info['email']} / {info['password']}")


if __name__ == "__main__":
    main()
