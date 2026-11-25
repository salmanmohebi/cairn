"""REST create routes honour `client_key` (a retry makes no second row), evidence that is
already linked logs no second event, and POST /decisions links related items at create time."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cairn.models.core import Event, Link


@pytest.fixture
def lab(client: TestClient, make_user, make_project, make_agent_token, make_user_token):
    owner = make_user("ada@example.org", "Ada Example")
    project = make_project(owner, slug="lab")
    return {
        "project": project,
        "agent": make_agent_token(owner),
        "person": make_user_token(owner),
        "base": "/api/projects/lab",
    }


def _count(db, model) -> int:
    db.rollback()
    return db.scalar(select(func.count()).select_from(model)) or 0


def _creates(base: str, dataset_slug: str, thread_target: str) -> list[tuple[str, str, dict]]:
    """(name, path, body) for every create route that takes a client_key."""
    return [
        ("decisions", f"{base}/decisions", {"title": "Use ERA5", "decision": "ERA5 only"}),
        ("ideas", f"{base}/ideas", {"title": "Try a UNet"}),
        ("tasks", f"{base}/tasks", {"title": "Clean the masks"}),
        ("datasets", f"{base}/datasets", {"name": "Snow daily"}),
        ("meetings", f"{base}/meetings", {"title": "Weekly", "date": date.today().isoformat()}),
        ("issues", f"{base}/issues", {"title": "NaN borders", "kind": "data_bug"}),
        ("results", f"{base}/findings", {"title": "UNet wins", "body": "RMSE 0.81"}),
        ("runs", f"{base}/runs", {"name": "baseline", "status": "running"}),
        (
            "comments",
            f"{base}/comments",
            {"target_type": "dataset", "target_id": dataset_slug, "body": "Looks fine"},
        ),
        (
            "pointers",
            f"{base}/pointers",
            {"owner_type": "dataset", "owner_id": dataset_slug, "path": "/data/snow.zarr"},
        ),
        ("threads", f"{base}/threads", {"title": "Which split?", "body": thread_target}),
    ]


@pytest.mark.parametrize("who", ["agent", "person"])
def test_rest_creates_honour_client_key(client: TestClient, lab, db, who, monkeypatch):
    from cairn import agent_safety

    monkeypatch.setattr(agent_safety, "WRITE_LIMITS", [])  # many writes in one test
    headers = lab[who]
    base = lab["base"]
    ds = client.post(f"{base}/datasets", json={"name": "Owner data"}, headers=headers)
    assert ds.status_code == 201, ds.text
    slug = ds.json()["slug"]
    for name, path, body in _creates(base, slug, "Train on 2020?"):
        key = f"{who}-{name}-1"
        first = client.post(path, json={**body, "client_key": key}, headers=headers)
        assert first.status_code == 201, (name, first.text)
        events = _count(db, Event)
        again = client.post(path, json={**body, "client_key": key}, headers=headers)
        assert again.status_code in (200, 201), (name, again.text)
        assert again.json()["id"] == first.json()["id"], name
        assert again.json().get("client_key") == key, name
        assert again.json().get("duplicate") is True, name  # the client knows nothing new was made
        assert _count(db, Event) == events, f"{name}: a retry logged a new event"
        # without a key (or with another key) a new row is made
        other = client.post(path, json={**body, "client_key": f"{key}-b"}, headers=headers)
        assert other.status_code == 201, (name, other.text)
        assert other.json()["id"] != first.json()["id"], name


def test_client_key_is_per_actor(client: TestClient, lab):
    """The same key from another actor (a person vs. an agent) makes its own row."""
    base = lab["base"]
    body = {"title": "Clean the masks", "client_key": "same-key"}
    a = client.post(f"{base}/tasks", json=body, headers=lab["agent"]).json()
    b = client.post(f"{base}/tasks", json=body, headers=lab["person"]).json()
    assert a["id"] != b["id"]


def test_lists_include_client_key(client: TestClient, lab):
    base, h = lab["base"], lab["agent"]
    client.post(f"{base}/datasets", json={"name": "Snow", "client_key": "ds-1"}, headers=h)
    client.post(f"{base}/threads", json={"title": "Q", "body": "Why?", "client_key": "t-1"},
                headers=h)  # fmt: skip
    client.post(f"{base}/meetings", json={"title": "Sync", "client_key": "m-1"}, headers=h)
    client.post(f"{base}/tasks", json={"title": "T", "client_key": "task-1"}, headers=h)
    assert client.get(f"{base}/datasets", headers=h).json()["items"][0]["client_key"] == "ds-1"
    assert client.get(f"{base}/threads", headers=h).json()["items"][0]["client_key"] == "t-1"
    assert client.get(f"{base}/meetings", headers=h).json()["items"][0]["client_key"] == "m-1"
    assert client.get(f"{base}/tasks", headers=h).json()["items"][0]["client_key"] == "task-1"


def test_adding_the_same_evidence_twice_logs_one_event(client: TestClient, lab, db):
    base, h = lab["base"], lab["agent"]
    run = client.post(f"{base}/runs", json={"name": "r1"}, headers=h).json()
    result = client.post(f"{base}/findings", json={"title": "R", "body": "x"}, headers=h).json()
    url = f"{base}/findings/{result['id']}/evidence"
    assert client.post(url, json={"type": "run", "id": run["id"]}, headers=h).status_code == 200
    db.rollback()
    kinds = lambda: list(  # noqa: E731
        db.scalars(select(Event.kind).where(Event.kind == "finding.evidence_added"))
    )
    assert len(kinds()) == 1
    again = client.post(url, json={"type": "run", "id": run["id"]}, headers=h)
    assert again.status_code == 200
    db.rollback()
    assert len(kinds()) == 1
    links = db.scalar(select(func.count()).select_from(Link).where(Link.rel == "evidence"))
    assert links == 1


def test_decision_links_at_create_time(client: TestClient, lab, db):
    base, h = lab["base"], lab["person"]
    issue = client.post(f"{base}/issues", json={"title": "Gaps", "kind": "data_bug"}, headers=h)
    run = client.post(f"{base}/runs", json={"name": "r1"}, headers=h).json()
    number = issue.json()["number"]
    d = client.post(
        f"{base}/decisions",
        json={
            "title": "Drop 2021",
            "decision": "Too many gaps",
            "links": [f"issue:{number}", f"run:{run['id']}"],
        },
        headers=h,
    )
    assert d.status_code == 201, d.text
    db.rollback()
    rows = db.scalars(
        select(Link).where(Link.src_type == "decision", Link.src_id == d.json()["id"])
    ).all()
    assert {(r.rel, r.dst_type) for r in rows} == {("relates", "issue"), ("relates", "run")}
    bad = client.post(f"{base}/decisions", json={"title": "X", "links": ["issue:999"]}, headers=h)
    assert bad.status_code == 422 and "not found" in bad.text
    bad = client.post(f"{base}/decisions", json={"title": "X", "links": ["nonsense"]}, headers=h)
    assert bad.status_code == 422
