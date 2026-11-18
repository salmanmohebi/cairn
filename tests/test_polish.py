"""Small fixes from the final review: permissions, validation, idempotent tools, importers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from cairn.importers import run_import
from cairn.importers.papers import parse_lines
from cairn.models.log import Step
from test_mcp import ToolFailed, agent_events, call


@pytest.fixture
def lab(make_user, make_project, add_member):
    owner = make_user("owner@example.org", "Olga Owner")
    viewer = make_user("viewer@example.org", "Vic Viewer")
    project = make_project(owner, slug="lab", name="Lab")
    add_member(project, viewer, "viewer")
    return owner, viewer, project


def test_entity_resolver_does_not_leak_other_projects(new_client, make_user, make_project):
    owner = make_user("o@example.org")
    make_project(owner, visibility="public", slug="open")
    secret = make_project(owner, slug="secret", name="Top secret")
    anon = new_client()
    r = anon.get(f"/api/projects/open/entities?refs=project:{secret.id}")
    assert r.status_code == 200
    assert r.json() == [] or all(x.get("title") != "Top secret" for x in r.json())


def test_archived_project_refuses_member_writes(new_client, login, lab):
    owner, viewer, _ = lab
    o = login(new_client(), owner)
    assert o.post("/api/projects/lab/archive").status_code == 200
    v = login(new_client(), viewer)
    r = v.post(
        "/api/projects/lab/comments",
        json={"target_type": "project", "target_id": lab[2].id, "body": "still writing"},
    )
    assert r.status_code == 409
    r = v.post(
        "/api/projects/lab/reactions",
        json={"target_type": "project", "target_id": lab[2].id, "kind": "like"},
    )
    assert r.status_code == 409


def test_editor_cannot_rename_project(new_client, login, make_user, lab, add_member):
    ed = make_user("ed@example.org")
    add_member(lab[2], ed, "editor")
    c = login(new_client(), ed)
    assert c.patch("/api/projects/lab", json={"name": "hacked"}).status_code == 403
    assert c.patch("/api/projects/lab", json={"description": "x"}).status_code == 403
    assert c.patch("/api/projects/lab", json={"start_here": "Read me"}).status_code == 200


def test_read_only_token_cannot_mark_notifications(new_client, lab, make_user_token):
    ro = make_user_token(lab[0], scopes=["read"])
    r = new_client().post("/api/notifications/read", json={"ids": None}, headers=ro)
    assert r.status_code == 403


def test_tracker_url_must_be_http(client, login, lab):
    login(client, lab[0])
    r = client.post(
        "/api/projects/lab/runs",
        json={"name": "r1", "tracker_url": "javascript:alert(document.domain)"},
    )
    assert r.status_code == 422
    r = client.post(
        "/api/projects/lab/runs", json={"name": "r1", "tracker_url": "https://example.org/r1"}
    )
    assert r.status_code == 201, r.text


def test_cookie_write_with_null_origin_is_refused(client, login, lab):
    login(client, lab[0])
    body = {"target_type": "project", "target_id": lab[2].id, "body": "hi"}
    r = client.post("/api/projects/lab/comments", json=body, headers={"Origin": "null"})
    assert r.status_code == 403
    r = client.post(
        "/api/projects/lab/comments", json=body, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert r.status_code == 403
    assert client.post("/api/projects/lab/comments", json=body).status_code == 201


def test_finish_step_twice_is_idempotent(client, db, lab, make_agent_token):
    tok = make_agent_token(lab[0])
    started = call(client, tok, "start_step", project="lab", title="Clip masks", why="NaN borders")
    first = call(client, tok, "finish_step", project="lab", step=started["ref"], status="done")
    db.rollback()
    row = db.scalar(select(Step).where(Step.id == started["id"]))
    ended = row.ended_at
    n_events = len(agent_events(db, lab[2].id, tok.agent_id))
    again = call(client, tok, "finish_step", project="lab", step=started["ref"], status="done")
    assert again["id"] == first["id"] and "already finished" in again["note"]
    db.rollback()
    assert db.scalar(select(Step.ended_at).where(Step.id == started["id"])) == ended
    assert len(agent_events(db, lab[2].id, tok.agent_id)) == n_events


def test_share_result_names_figure_keys(client, lab, make_agent_token):
    tok = make_agent_token(lab[0])
    with pytest.raises(ToolFailed, match="data_base64"):
        call(
            client,
            tok,
            "share_result",
            project="lab",
            title="Elevation helps",
            body="x",
            figures=[{"filename": "fig.png", "content_base64": "aGk="}],
        )


def test_papers_plain_heading_ends_at_blank_line():
    text = "INR:\n- https://arxiv.org/abs/2401.01234\n\nhttps://arxiv.org/abs/2401.09999\n"
    entries, _ = parse_lines(text)
    assert entries[0].tags == ["inr"]
    assert entries[1].tags == []


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_git_stage_override_no_merges_and_group_switch(
    db, make_user, make_project, actor_for, tmp_path: Path
):
    from test_importers_git import _commit, _git

    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, {"a.py": "x"}, "First", "2026-11-03T09:00:00+00:00")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"b.py": "x"}, "Side work", "2026-11-03T10:00:00+00:00")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, {"c.py": "x"}, "Main work", "2026-11-03T11:00:00+00:00")
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "side",
        "-m",
        "Merge branch 'side'",
        date="2026-11-03T12:00:00+00:00",
    )
    subprocess.run(["git", "-C", str(repo), "log", "--oneline"], check=True, capture_output=True)

    u = make_user("ada@example.org")
    p = make_project(u)
    res = run_import(db, p, actor_for(u), "git", repo, {"stage": "data", "no_merges": True})
    db.commit()
    steps = list(db.scalars(select(Step).where(Step.project_id == p.id)))
    assert res.created == 3
    assert {s.stage for s in steps} == {"data"}
    assert not any(s.title.startswith("Merge") for s in steps)
    # importing the same history per day adds nothing new
    res = run_import(db, p, actor_for(u), "git", repo, {"group": "day", "no_merges": True})
    db.commit()
    assert res.created == 0
    assert any("already imported" in w for w in res.warnings)


def test_manage_add_user_when_signup_is_off(settings, client, make_user):
    from typer.testing import CliRunner

    from cairn import manage

    make_user("first@example.org")
    settings.allow_signup = False
    r = client.post(
        "/api/auth/register",
        json={"email": "new@example.org", "name": "New Person", "password": "long-password"},
    )
    assert r.status_code == 403
    runner = CliRunner()
    res = runner.invoke(
        manage.app,
        ["add-user", "new@example.org", "--name", "New Person", "--password-stdin"],
        input="long-password\n",
    )
    assert res.exit_code == 0, res.output
    login = client.post(
        "/api/auth/login", json={"email": "new@example.org", "password": "long-password"}
    )
    assert login.status_code == 200
    again = runner.invoke(
        manage.app,
        ["add-user", "new@example.org", "--name", "X", "--password-stdin"],
        input="long-password\n",
    )
    assert again.exit_code == 1
    res = runner.invoke(
        manage.app, ["set-password", "new@example.org", "--password-stdin"], input="other-pass-1\n"
    )
    assert res.exit_code == 0, res.output
    login = client.post(
        "/api/auth/login", json={"email": "new@example.org", "password": "other-pass-1"}
    )
    assert login.status_code == 200
