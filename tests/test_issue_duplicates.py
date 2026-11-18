"""Regression: a data bug is reported once. The issue form (GET /issues/similar) and the MCP tool
report_issue find open issues with a close title or on the same data."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from cairn.api.data import title_similarity
from cairn.models import Issue
from test_mcp import call

FIRST = "Cloudy pixels are stored as 'no snow' in the satellite maps"


@pytest.fixture
def lab(client, login, make_user, make_project, add_member):
    """Ana owns "lab": a dataset with a pointer and issue #1 that affects the dataset."""
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    project = make_project(ana, slug="lab")
    add_member(project, vic, "viewer")
    login(client, ana)
    base = "/api/projects/lab"
    loc = client.post(f"{base}/locations", json={"name": "store", "kind": "hpc", "root": "/s"})
    assert loc.status_code == 201, loc.text
    ds = client.post(f"{base}/datasets", json={"name": "Satellite snow maps"}).json()
    ptr = client.post(
        f"{base}/pointers",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "location_id": loc.json()["id"],
            "path": "snow/2020.zarr",
            "kind": "zarr",
        },
    )
    assert ptr.status_code == 201, ptr.text
    r = client.post(
        f"{base}/issues",
        json={"title": FIRST, "affects": [{"type": "dataset", "id": ds["id"]}]},
    )
    assert r.status_code == 201, r.text
    other = client.post(f"{base}/issues", json={"title": "Run config lost the seed"})
    assert other.status_code == 201
    return {"ana": ana, "vic": vic, "project": project, "ds": ds, "ptr": ptr.json()}


def test_title_similarity():
    assert title_similarity("Cloudy pixels stored as no snow", FIRST) >= 0.75
    assert title_similarity("snow", FIRST) < 0.4  # one shared word is not enough
    assert title_similarity("Run config lost the seed", FIRST) == 0.0
    assert title_similarity("", FIRST) == 0.0


def test_similar_finds_close_title(client, lab):
    r = client.get(
        "/api/projects/lab/issues/similar", params={"title": "Cloudy pixels stored as no snow"}
    )
    assert r.status_code == 200, r.text
    items = r.json()
    assert [i["issue"]["number"] for i in items] == [1]
    assert items[0]["likely_duplicate"] is True
    assert items[0]["reasons"] == ["Similar title"]


def test_similar_finds_issue_on_same_data(client, lab):
    """Different words, but the same dataset (or one of its pointers): still shown."""
    url = "/api/projects/lab/issues/similar"
    for ref in (f"dataset:{lab['ds']['slug']}", f"pointer:{lab['ptr']['id']}"):
        items = client.get(url, params={"title": "Wrong values in March", "affects": ref}).json()
        assert [i["issue"]["number"] for i in items] == [1], ref
        assert items[0]["same_target"] is True
        assert items[0]["likely_duplicate"] is False
        assert items[0]["reasons"] == ["Affects the same dataset"]
    # unknown refs are ignored, closed issues are not shown, exclude leaves one out
    assert client.get(url, params={"title": "x", "affects": "dataset:nope"}).json() == []
    items = client.get(url, params={"title": FIRST, "exclude": "1"}).json()
    assert items == []
    assert client.patch("/api/projects/lab/issues/1", json={"status": "fixed"}).status_code == 200
    assert client.get(url, params={"title": FIRST}).json() == []


def test_similar_needs_read_access(client, new_client, login, lab):
    url = "/api/projects/lab/issues/similar"
    assert new_client().get(url, params={"title": FIRST}).status_code == 404
    viewer = login(new_client(), lab["vic"])
    assert viewer.get(url, params={"title": FIRST}).status_code == 200


def test_mcp_report_issue_does_not_create_a_duplicate(client, db, lab, make_agent_token):
    tok = make_agent_token(lab["ana"])
    out = call(
        client,
        tok,
        "report_issue",
        project="lab",
        title="Cloudy pixels stored as no snow",
        affects=[f"dataset:{lab['ds']['slug']}"],
    )
    assert out["created"] is False
    assert out["duplicate_of"]["number"] == 1
    assert "update_issue" in out["hint"]
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Issue)) == 2
    # The agent checked and it is a different problem: it can still create it.
    out = call(
        client,
        tok,
        "report_issue",
        project="lab",
        title="Cloudy pixels stored as no snow",
        allow_duplicate=True,
    )
    assert out["created"] is True and out["number"] == 3
    assert [d["number"] for d in out["possible_duplicates"]] == [1]


def test_mcp_report_issue_lists_weaker_matches(client, lab, make_agent_token):
    tok = make_agent_token(lab["ana"])
    out = call(
        client,
        tok,
        "report_issue",
        project="lab",
        title="Wrong values in March",
        affects=[f"pointer:{lab['ptr']['id']}"],
    )
    assert out["created"] is True and out["number"] == 3
    dup = out["possible_duplicates"]
    assert [d["number"] for d in dup] == [1]
    assert dup[0]["same_target"] is True and dup[0]["likely_duplicate"] is False
