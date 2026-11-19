"""Home summary (PLAN C1): GET /home-summary, POST /home-summary/seen and /checklist."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

import cairn.app as cairn_app
from cairn.api import home as home_api
from cairn.app import create_app
from cairn.auth import FULL_SCOPES, Actor
from cairn.db import utcnow
from cairn.events import record_event
from cairn.models.core import Membership, Notification, Project
from cairn.models.log import Finding, Step

HOME_ROUTER = ("cairn.api.home", "/api/projects/{slug}")


@pytest.fixture
def app(settings, monkeypatch):
    # The router is registered in app.ROUTERS by the integration step; until then add it here.
    if HOME_ROUTER not in cairn_app.ROUTERS:
        monkeypatch.setattr(cairn_app, "ROUTERS", [*cairn_app.ROUTERS, HOME_ROUTER])
    home_api._VISIT_START.clear()
    return create_app(settings)


def _summary(client, slug):
    r = client.get(f"/api/projects/{slug}/home-summary")
    assert r.status_code == 200, r.text
    return r.json()


def test_empty_project_shows_checklist_to_owner(client, make_user, make_project, login):
    owner = make_user("owner@example.org")
    p = make_project(owner)
    login(client, owner)
    data = _summary(client, p.slug)
    assert data["member"] is True
    assert data["role"] == "owner"
    cl = data["checklist"]
    assert cl["show"] is True
    assert [i["key"] for i in cl["items"]] == ["start_here", "invite", "dataset", "agent", "result"]
    assert cl["done"] == 0 and cl["total"] == 5
    # first visit: nothing to compare with
    assert data["since"]["first_visit"] is True
    assert data["needs_you"]["total"] == 0
    assert data["new_member"] is False  # owners do not get the "New here?" banner


def test_checklist_items_check_from_counts(client, db, make_user, make_project, add_member, login):
    owner = make_user("owner@example.org")
    p = make_project(owner)
    add_member(p, make_user("tom@example.org"), "editor")
    login(client, owner)
    r = client.patch(f"/api/projects/{p.slug}", json={"start_here": "# Read me\nThe goal."})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/projects/{p.slug}/findings", json={"title": "Bias is 2 K"})
    assert r.status_code in (200, 201), r.text
    cl = _summary(client, p.slug)["checklist"]
    done = {i["key"]: i["done"] for i in cl["items"]}
    assert done == {
        "start_here": True,
        "invite": True,
        "dataset": False,
        "agent": False,
        "result": True,
    }
    assert cl["done"] == 3


def test_checklist_hidden_for_viewers_and_dismiss_needs_editor(
    client, new_client, make_user, make_project, add_member, login
):
    owner = make_user("owner@example.org")
    viewer = make_user("viewer@example.org")
    p = make_project(owner)
    add_member(p, viewer, "viewer")
    vc = login(new_client(), viewer)
    assert _summary(vc, p.slug)["checklist"]["show"] is False
    assert vc.post(f"/api/projects/{p.slug}/home-summary/checklist", json={}).status_code == 403

    login(client, owner)
    r = client.post(f"/api/projects/{p.slug}/home-summary/checklist", json={"dismissed": True})
    assert r.status_code == 200, r.text
    assert r.json()["show"] is False and r.json()["dismissed_at"]
    assert _summary(client, p.slug)["checklist"]["show"] is False
    r = client.post(f"/api/projects/{p.slug}/home-summary/checklist", json={"dismissed": False})
    assert r.json()["show"] is True


def test_needs_you_lists_my_work(
    client,
    db,
    make_user,
    make_project,
    add_member,
    login,
    make_agent_token,
):
    owner = make_user("owner@example.org", name="Lena")
    tom = make_user("tom@example.org", name="Tom")
    p = make_project(owner)
    add_member(p, tom, "editor")
    login(client, owner)
    slug = p.slug
    # a task and an issue assigned to me, one task for Tom
    r = client.post(
        f"/api/projects/{slug}/tasks",
        json={"title": "Regrid ERA5", "assignee_user_id": owner.id},
    )
    assert r.status_code in (200, 201), r.text
    client.post(
        f"/api/projects/{slug}/tasks", json={"title": "Not mine", "assignee_user_id": tom.id}
    )
    r = client.post(
        f"/api/projects/{slug}/issues",
        json={"title": "Wrong units", "assignee_user_id": owner.id},
    )
    assert r.status_code in (200, 201), r.text
    # Tom mentions me in a discussion
    from fastapi.testclient import TestClient

    tc = login(TestClient(client.app), tom)
    r = tc.post(
        f"/api/projects/{slug}/threads",
        json={"title": "Units?", "body": "@Lena can you check the units?"},
    )
    assert r.status_code in (200, 201), r.text
    # Tom asks me to check a result (C3 review_requested)
    f = Finding(project_id=p.id, title="Bias is 2 K", created_by_user_id=tom.id)
    db.add(f)
    db.flush()
    ev = record_event(
        db,
        p.id,
        Actor(user=tom, scopes=FULL_SCOPES),
        "finding.check_requested",
        "finding",
        f.id,
        "Asked for a check of Bias is 2 K",
    )
    db.add(
        Notification(user_id=owner.id, project_id=p.id, event_id=ev.id, reason="review_requested")
    )
    # a step of my agent that has been running for two days
    headers = make_agent_token(owner)
    r = client.post(
        f"/api/projects/{slug}/steps",
        json={"title": "Train unet", "status": "running"},
        headers=headers,
    )
    assert r.status_code in (200, 201), r.text
    db.commit()
    step = db.scalar(select(Step).where(Step.title == "Train unet"))
    step.started_at = utcnow() - timedelta(days=2)
    step.created_at = utcnow() - timedelta(days=2)
    db.commit()

    needs = _summary(client, slug)["needs_you"]
    assert [t["title"] for t in needs["tasks"]] == ["Regrid ERA5"]
    assert needs["tasks"][0]["url"].startswith(f"/p/{slug}/tasks/")
    assert [i["title"] for i in needs["issues"]] == ["Wrong units"]
    assert needs["mentions_total"] == 1
    assert needs["checks_total"] == 1
    assert needs["checks"][0]["url"].startswith(f"/p/{slug}/results/")
    assert [s["title"] for s in needs["stale_steps"]] == ["Train unet"]
    assert needs["total"] == 5


def test_since_last_visit_counts_others_and_stays_during_visit(
    client, db, make_user, make_project, add_member, login
):
    owner = make_user("owner@example.org")
    tom = make_user("tom@example.org")
    p = make_project(owner)
    add_member(p, tom, "editor")
    login(client, owner)
    slug = p.slug
    r = client.post(f"/api/projects/{slug}/home-summary/seen")
    assert r.status_code == 200, r.text
    # pretend my last visit was two hours ago
    m = db.scalar(select(Membership).where(Membership.user_id == owner.id))
    m.last_seen_at = utcnow() - timedelta(hours=2)
    db.commit()
    home_api._VISIT_START.clear()

    tom_actor = Actor(user=tom, scopes=FULL_SCOPES)
    for kind, etype in [
        ("finding.created", "finding"),
        ("idea.created", "idea"),
        ("idea.created", "idea"),
    ]:
        record_event(db, p.id, tom_actor, kind, etype, "x", "new thing")
    # my own work does not count
    record_event(
        db, p.id, Actor(user=owner, scopes=FULL_SCOPES), "idea.created", "idea", "y", "mine"
    )
    db.commit()

    since = _summary(client, slug)["since"]
    assert since["first_visit"] is False
    assert since["counts"]["results"] == 1
    assert since["counts"]["ideas"] == 2
    assert since["total"] == 3

    # mark seen: the summary keeps counting from the start of this visit
    assert client.post(f"/api/projects/{slug}/home-summary/seen").status_code == 200
    again = _summary(client, slug)["since"]
    assert again["counts"]["ideas"] == 2
    assert again["since"] == since["since"]


def test_seen_does_not_touch_project_folder_fields(client, db, make_user, make_project, login):
    owner = make_user("owner@example.org")
    p = make_project(owner)
    login(client, owner)
    before = db.scalar(select(Membership).where(Membership.user_id == owner.id)).prefs
    assert client.post(f"/api/projects/{p.slug}/home-summary/seen").status_code == 200
    db.rollback()
    m = db.scalar(select(Membership).where(Membership.user_id == owner.id))
    assert m.last_seen_at is not None
    assert m.prefs == before


def test_new_member_banner_until_first_visit(
    new_client, make_user, make_project, add_member, login
):
    owner = make_user("owner@example.org")
    tom = make_user("tom@example.org")
    p = make_project(owner)
    add_member(p, tom, "editor")
    tc = login(new_client(), tom)
    assert _summary(tc, p.slug)["new_member"] is True
    tc.post(f"/api/projects/{p.slug}/home-summary/seen")
    assert _summary(tc, p.slug)["new_member"] is False


def test_public_project_anonymous_gets_empty_summary(anon_client, make_user, make_project):
    owner = make_user("owner@example.org")
    p = make_project(owner, visibility="public")
    data = _summary(anon_client, p.slug)
    assert data["member"] is False
    assert data["since"] is None
    assert data["checklist"]["show"] is False
    assert data["needs_you"]["total"] == 0
    assert anon_client.post(f"/api/projects/{p.slug}/home-summary/seen").status_code == 401


def test_private_project_hidden_from_strangers(client, new_client, make_user, make_project, login):
    owner = make_user("owner@example.org")
    p = make_project(owner)
    stranger = login(new_client(), make_user("x@example.org"))
    assert stranger.get(f"/api/projects/{p.slug}/home-summary").status_code == 404


def test_checklist_dismissed_column_used(client, db, make_user, make_project, login):
    owner = make_user("owner@example.org")
    p = make_project(owner)
    login(client, owner)
    r = client.post(f"/api/projects/{p.slug}/home-summary/checklist", json={"dismissed": True})
    assert r.status_code == 200, r.text
    db.rollback()
    value = db.scalar(select(Project.checklist_dismissed_at).where(Project.id == p.id))
    assert value is not None


def test_app_without_registration_still_works(settings):
    # create_app must work whether or not the router is registered (no import side effects)
    assert create_app(settings) is not None
