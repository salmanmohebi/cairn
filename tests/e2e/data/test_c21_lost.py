"""Scenario 21 (new part): SIGKILL -> "Lost?" within 30 min of the last heartbeat.

`cairn run` is killed with SIGKILL (with its child): nothing can mark the run. Time is moved by
editing the timestamps of that one run in the live server's own SQLite file
(CAIRN_E2E_DATA/cairn.db; only rows of the test's own new project are touched).
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import BASE, CLI, P, Person, make_repo, page_for, wait_for

DATA = os.environ.get("CAIRN_E2E_DATA")
pytestmark = pytest.mark.skipif(not DATA, reason="set CAIRN_E2E_DATA (the live server's data dir)")

LONG = "import time\nprint('started', flush=True)\ntime.sleep(120)\n"


def _start_and_kill(owner: Person, slug: str, repo: Path, home: Path) -> str:
    e = dict(
        os.environ,
        HOME=str(home),
        CAIRN_CONFIG=str(home / "c.toml"),
        CAIRN_URL=BASE,
        CAIRN_TOKEN=owner.token,
        CAIRN_PROJECT=slug,
        GIT_CONFIG_GLOBAL=str(home / ".gitconfig"),
    )
    proc = subprocess.Popen(
        CLI + ["run", "--force", "--name", "killed hard", "--", sys.executable, "long.py"],
        cwd=repo,
        env=e,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
    )
    rid = wait_for(
        lambda: next(iter(x["id"] for x in owner.api.get(P(slug, "/runs")).json()["items"]), None),
        timeout=30,
    )
    assert rid
    wait_for(lambda: False, timeout=1.5)
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=30)
    return rid


def _db() -> sqlite3.Connection:
    return sqlite3.connect(Path(DATA) / "cairn.db", timeout=30)


def _shift(rid: str, *, heartbeat_min: float | None, other_min: float) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    fmt = "%Y-%m-%d %H:%M:%S.%f"
    other = (now - timedelta(minutes=other_min)).strftime(fmt)
    hb = (
        (now - timedelta(minutes=heartbeat_min)).strftime(fmt)
        if heartbeat_min is not None
        else None
    )
    con = _db()
    with con:
        con.execute(
            "update runs set started_at=?, created_at=?, updated_at=?, heartbeat_at=? where id=?",
            (other, other, other, hb, rid),
        )
    con.close()


def test_21_sigkill_after_a_heartbeat_is_lost_after_30_min(
    owner: Person, tmp_path: Path, home: Path, browser
) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"long.py": LONG})
    rid = _start_and_kill(owner, slug, repo, home)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "running" and run["lost"] is False
    _shift(rid, heartbeat_min=29, other_min=40)
    assert owner.api.get(P(slug, f"/runs/{rid}")).json()["lost"] is False
    _shift(rid, heartbeat_min=31, other_min=40)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["lost"] is True, run
    # MCP twin: find_runs says lost
    err, fr = owner.mcp().call("find_runs", project=slug)
    assert not err and fr["runs"][0]["status"] == "lost", fr
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs/{rid}")
    page.get_by_role("heading", name="killed hard").first.wait_for()
    page.get_by_text("Lost?").first.wait_for()


def test_21_sigkill_before_the_first_heartbeat(owner: Person, tmp_path: Path, home: Path) -> None:
    """The usual SIGKILL (OOM killer, node crash) comes in the first minutes. `cairn run` sends
    its first heartbeat only after 10 minutes; since round 1 the create sets heartbeat_at (the
    server's time), so the 30-minute rule applies from the start."""
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"long.py": LONG})
    rid = _start_and_kill(owner, slug, repo, home)
    con = _db()
    hb = con.execute("select heartbeat_at from runs where id=?", (rid,)).fetchone()[0]
    con.close()
    assert hb is not None, "the create of `cairn run` sets no heartbeat_at"
    _shift(rid, heartbeat_min=35, other_min=35)  # move all run times back, heartbeat_at included
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["lost"] is True, (
        f"run killed 35 min ago (before its first heartbeat; heartbeat_at at create = {hb!r}) "
        f"is not 'Lost?': status={run['status']} lost={run['lost']}"
    )


def test_21_mcp_get_entity_says_lost(owner: Person, tmp_path: Path, home: Path) -> None:
    """An agent that reads one run (get_entity) should learn it is "Lost?" like the run page and
    find_runs say."""
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"long.py": LONG})
    rid = _start_and_kill(owner, slug, repo, home)
    _shift(rid, heartbeat_min=31, other_min=40)
    assert owner.api.get(P(slug, f"/runs/{rid}")).json()["lost"] is True
    err, ent = owner.mcp().call("get_entity", project=slug, ref=f"run:{rid}")
    assert not err, ent
    assert "lost" in str(ent).lower(), "get_entity(run) has no lost signal: " + str(ent)[:400]
