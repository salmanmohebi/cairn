"""Scenario 21 after the round-1 fix (fixer 3): `cairn run` sets heartbeat_at when it creates the
run, so a job SIGKILLed before its first heartbeat is "Lost?" 30 min after the start (the real
clock is moved by shifting every time of the run, heartbeat_at included, 35 / 29 minutes back).
"""

from __future__ import annotations

from pathlib import Path

from test_c21_lost import LONG, _db, _shift, _start_and_kill, pytestmark  # noqa: F401

from conftest import P, Person, make_repo


def test_21_fix_sigkill_before_the_first_heartbeat(
    owner: Person, tmp_path: Path, home: Path
) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"long.py": LONG})
    rid = _start_and_kill(owner, slug, repo, home)
    con = _db()
    hb = con.execute("select heartbeat_at from runs where id=?", (rid,)).fetchone()[0]
    con.close()
    assert hb is not None, "the create of `cairn run` sets no heartbeat_at"
    _shift(rid, heartbeat_min=29, other_min=29)
    assert owner.api.get(P(slug, f"/runs/{rid}")).json()["lost"] is False
    _shift(rid, heartbeat_min=35, other_min=35)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "running" and run["lost"] is True, run
    err, ent = owner.mcp().call("get_entity", project=slug, ref=f"run:{rid}")
    assert not err and ent["lost"] is True and "Lost?" in ent["lost_why"], ent
