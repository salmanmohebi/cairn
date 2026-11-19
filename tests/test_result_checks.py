"""Final round, PLAN C3 (decision D5): only a person other than the author checks a result, with
a note; agents ask for a check; a new issue on the evidence asks for a re-check."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models.core import Notification


@pytest.fixture
def team(db, client, new_client, login, make_user, make_project, add_member, make_agent_token):
    ana = make_user("ana@example.org", "Ana")
    tom = make_user("tom@example.org", "Tom")
    vic = make_user("vic@example.org", "Vic")
    gus = make_user("gus@example.org", "Gus")
    p = make_project(ana, "private", slug="lab")
    add_member(p, tom, "editor")
    add_member(p, vic, "viewer")
    add_member(p, gus, "guest")
    login(client, ana)
    ds = client.post("/api/projects/lab/datasets", json={"name": "ERA5"}).json()
    run = client.post(
        "/api/projects/lab/runs", json={"name": "unet", "inputs": [f"dataset:{ds['id']}"]}
    ).json()
    result = client.post(
        "/api/projects/lab/findings",
        json={"title": "UNet beats the baseline", "evidence": [f"run:{run['id']}"]},
    ).json()
    return {
        "p": p,
        "ana": ana,
        "tom": tom,
        "vic": vic,
        "gus": gus,
        "ds": ds,
        "run": run,
        "result": result,
        "author": client,
        "other": login(new_client(), tom),
        "agent": make_agent_token(tom),
    }


def _url(team) -> str:
    return f"/api/projects/lab/findings/{team['result']['id']}"


def test_author_cannot_check_own_result(team) -> None:
    r = team["author"].patch(_url(team), json={"status": "checked", "check_note": "looks fine"})
    assert r.status_code == 403
    assert "Ask a teammate" in r.json()["detail"]
    # nor create a result that starts as checked
    r = team["author"].post("/api/projects/lab/findings", json={"title": "X", "status": "checked"})
    assert r.status_code == 403


def test_other_person_checks_with_a_note(team, db) -> None:
    other = team["other"]
    r = other.patch(_url(team), json={"status": "checked"})
    assert r.status_code == 422 and "check note" in r.json()["detail"]
    r = other.patch(_url(team), json={"status": "checked", "check_note": "  reran unet  "})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "checked" and out["check_note"] == "reran unet"
    assert out["checked_by"] == {"id": team["tom"].id, "name": "Tom"}
    assert out["checked_at"] and out["needs_recheck"] is False
    # only the checker may edit the note
    r = team["author"].patch(_url(team), json={"check_note": "changed"})
    assert r.status_code == 403
    r = other.patch(_url(team), json={"check_note": "reran unet twice"})
    assert r.status_code == 200 and r.json()["check_note"] == "reran unet twice"
    # back to draft clears the check
    r = team["author"].patch(_url(team), json={"status": "draft"})
    assert r.status_code == 200
    assert r.json()["checked_by"] is None and r.json()["check_note"] == ""


def test_agent_cannot_check_but_can_request(team, client, db) -> None:
    agent = team["agent"]
    r = client.patch(
        _url(team), json={"status": "checked", "check_note": "I reran it"}, headers=agent
    )
    assert r.status_code == 403 and "agent" in r.json()["detail"].lower()
    r = client.post(
        _url(team) + "/request-check",
        json={"user_ids": [team["vic"].id], "note": "please rerun the eval"},
        headers=agent,
    )
    assert r.status_code == 200, r.text
    db.rollback()
    notes = db.scalars(select(Notification).where(Notification.user_id == team["vic"].id)).all()
    assert [n.reason for n in notes] == ["review_requested"]


def test_request_check_validates_people(team) -> None:
    url = _url(team) + "/request-check"
    author = team["author"]
    assert author.post(url, json={"user_ids": []}).status_code == 422
    r = author.post(url, json={"user_ids": [team["ana"].id]})
    assert r.status_code == 422  # the author
    r = author.post(url, json={"user_ids": [team["gus"].id]})
    assert r.status_code == 422  # a guest
    r = author.post(url, json={"user_ids": ["nobody"]})
    assert r.status_code == 422
    r = author.post(url, json={"user_ids": [team["tom"].id, team["tom"].id]})
    assert r.status_code == 200


def test_new_issue_on_evidence_needs_recheck(team) -> None:
    other, author = team["other"], team["author"]
    r = other.patch(_url(team), json={"status": "checked", "check_note": "reran unet"})
    assert r.status_code == 200 and r.json()["needs_recheck"] is False
    # an issue on the data the run was trained on, opened after the check
    issue = author.post(
        "/api/projects/lab/issues",
        json={
            "title": "ERA5 2020 has a gap",
            "affects": [{"type": "dataset", "id": team["ds"]["id"]}],
        },
    ).json()
    out = author.get(_url(team)).json()
    assert out["needs_recheck"] is True
    listed = author.get("/api/projects/lab/findings").json()["items"]
    assert listed[0]["needs_recheck"] is True
    # a new check clears it
    r = other.patch(_url(team), json={"status": "checked", "check_note": "reran after the gap"})
    assert r.status_code == 200 and r.json()["needs_recheck"] is False
    # fixing the issue later asks again (the result was checked on the buggy data)
    r = author.patch(f"/api/projects/lab/issues/{issue['number']}", json={"status": "fixed"})
    assert r.status_code == 200, r.text
    assert author.get(_url(team)).json()["needs_recheck"] is True
