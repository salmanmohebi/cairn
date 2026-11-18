"""Module A (data): issues, status workflow, affects links and impact."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models import Event, Finding, Run, Step


@pytest.fixture
def setup(db, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    ed = make_user("ed@example.org", "Ed")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    for p in (priv, pub):
        add_member(p, ed, "editor")
        add_member(p, vic, "viewer")
    return {"ana": ana, "ed": ed, "vic": vic, "sam": sam, "priv": priv, "pub": pub}


def _kinds(db, project):
    db.rollback()  # end the read snapshot so we see the API writes
    return [
        e.kind
        for e in db.scalars(
            select(Event).where(Event.project_id == project.id, Event.entity_type == "issue")
        )
    ]


def test_issue_create_and_workflow(client, login, setup, db):
    login(client, setup["ana"])
    base = "/api/projects/priv/issues"
    ds = client.post("/api/projects/priv/datasets", json={"name": "Precip"}).json()
    r = client.post(
        base,
        json={
            "title": "Precipitation is in m, not mm",
            "body": "Values are 1000x too small.",
            "kind": "data_bug",
            "severity": "high",
            "stage": "data",
            "assignee_user_id": setup["ed"].id,
            "affects": [{"type": "dataset", "id": ds["slug"], "note": "all years"}],
        },
    )
    assert r.status_code == 201, r.text
    issue = r.json()
    assert issue["number"] == 1 and issue["status"] == "open"
    assert issue["assignee"] == {"id": setup["ed"].id, "name": "Ed"}
    assert issue["affects"][0]["target"]["id"] == ds["id"]
    assert issue["affects"][0]["note"] == "all years"
    assert client.post(base, json={"title": "Second"}).json()["number"] == 2
    # payload has assignee (for notifications) and stage
    db.rollback()  # end the read snapshot so we see the API writes
    ev = db.scalar(select(Event).where(Event.kind == "issue.opened"))
    assert ev.payload["assignee_user_id"] == setup["ed"].id and ev.stage == "data"
    # by number or id, also "#1"
    assert client.get(f"{base}/1").json()["id"] == issue["id"]
    assert client.get(f"{base}/{issue['id']}").json()["number"] == 1
    assert client.get(f"{base}/%231").json()["number"] == 1
    # workflow
    assert client.patch(f"{base}/1", json={"status": "confirmed"}).json()["status"] == "confirmed"
    client.patch(f"{base}/1", json={"workaround": "Multiply by 1000."})
    client.patch(f"{base}/1", json={"status": "fixed"})
    client.patch(f"{base}/1", json={"status": "open"})
    client.patch(f"{base}/1", json={"assignee_user_id": None})
    client.patch(f"{base}/1", json={"severity": "critical"})
    assert _kinds(db, setup["priv"]) == [
        "issue.opened",
        "issue.opened",
        "issue.confirmed",
        "issue.workaround_added",
        "issue.resolved",
        "issue.reopened",
        "issue.unassigned",
        "issue.updated",
    ]
    got = client.get(f"{base}/1").json()
    assert got["workaround"] == "Multiply by 1000." and got["assignee"] is None
    # bad values
    assert client.patch(f"{base}/1", json={"status": "done"}).status_code == 422
    assert client.patch(f"{base}/1", json={"assignee_user_id": setup["sam"].id}).status_code == 422
    assert (
        client.post(base, json={"title": "x", "affects": [{"type": "run", "id": "zz"}]}).status_code
        == 404
    )
    assert client.get(f"{base}/99").status_code == 404
    # search
    hits = client.get("/api/projects/priv/search", params={"q": "precipitation"}).json()["items"]
    assert any(h["type"] == "issue" and h["title"].startswith("#1") for h in hits)
    info = client.get("/api/projects/priv/entities/issue/1").json()
    assert info["url"] == "/p/priv/issues/1"


def test_issue_filters(client, login, setup):
    login(client, setup["ana"])
    base = "/api/projects/priv/issues"
    ds = client.post("/api/projects/priv/datasets", json={"name": "D"}).json()
    p = client.post(
        "/api/projects/priv/pointers",
        json={"owner_type": "dataset", "owner_id": ds["id"], "path": "x.nc"},
    ).json()
    client.post(
        base, json={"title": "low one", "severity": "low", "kind": "question", "stage": "data"}
    )
    client.post(
        base,
        json={
            "title": "crit one",
            "severity": "critical",
            "kind": "erratum",
            "stage": "write",
            "affects": [{"type": "pointer", "id": p["id"]}],
        },
    )
    client.post(
        base, json={"title": "fixed one", "status": "fixed", "assignee_user_id": setup["ed"].id}
    )

    def nums(**params):
        return [i["number"] for i in client.get(base, params=params).json()["items"]]

    assert nums() == [3, 2, 1]
    assert nums(sort="old") == [1, 2, 3]
    assert nums(sort="severity")[0] == 2
    assert nums(status="active") == [2, 1]
    assert nums(status="fixed") == [3]
    assert nums(severity="critical,low") == [2, 1]
    assert nums(kind="erratum") == [2]
    assert nums(stage="write") == [2]
    assert nums(assignee=setup["ed"].id) == [3]
    assert nums(assignee="none") == [2, 1]
    assert nums(q="crit") == [2]
    assert nums(q="#3") == [3]
    # an issue on a pointer counts for its dataset
    assert nums(affects_type="dataset", affects_id=ds["slug"]) == [2]
    assert nums(affects_type="pointer", affects_id=p["id"]) == [2]


def test_affects_links_and_impact(client, login, setup, db):
    login(client, setup["ana"])
    pid = setup["priv"].id
    actor = {"created_by_user_id": setup["ana"].id}
    raw = client.post("/api/projects/priv/datasets", json={"name": "Raw"}).json()
    clean = client.post("/api/projects/priv/datasets", json={"name": "Clean"}).json()
    step = Step(project_id=pid, title="Clean the raw data", stage="data", **actor)
    run = Run(project_id=pid, name="unet-v1", **actor)
    finding = Finding(project_id=pid, title="UNet beats baseline", **actor)
    db.add_all([step, run, finding])
    db.commit()
    links = [
        ("step", step.id, "derived_from", "dataset", raw["id"]),
        ("dataset", clean["id"], "produced_by", "step", step.id),
        ("run", run.id, "derived_from", "dataset", clean["id"]),
        ("finding", finding.id, "evidence", "run", run.id),
    ]
    for st, si, rel, dt, di in links:
        r = client.post(
            "/api/projects/priv/links",
            json={"src_type": st, "src_id": si, "rel": rel, "dst_type": dt, "dst_id": di},
        )
        assert r.status_code == 201, r.text
    base = "/api/projects/priv/issues"
    issue = client.post(base, json={"title": "Raw has duplicate rows"}).json()
    r = client.post(f"{base}/1/affects", json={"type": "dataset", "id": raw["slug"]})
    assert r.status_code == 201 and len(r.json()["affects"]) == 1
    # idempotent
    assert (
        len(
            client.post(f"{base}/1/affects", json={"type": "dataset", "id": raw["id"]}).json()[
                "affects"
            ]
        )
        == 1
    )
    imp = client.get("/api/projects/priv/impact/issue/1").json()
    by_type = {i["type"]: i for i in imp["items"]}
    assert by_type["dataset"]["depth"] in (1, 3)
    assert {i["title"] for i in imp["items"]} >= {"Raw", "Clean", "unet-v1", "UNet beats baseline"}
    finding_item = next(i for i in imp["items"] if i["type"] == "finding")
    assert finding_item["depth"] == 5 and finding_item["via"] == "evidence"
    assert [p["type"] for p in finding_item["path"]] == [
        "issue",
        "dataset",
        "step",
        "dataset",
        "run",
        "finding",
    ]
    # fixed_by shows steps/runs that fix it
    fix = Step(project_id=pid, title="Drop duplicates", stage="data", **actor)
    db.add(fix)
    db.commit()
    client.post(
        "/api/projects/priv/links",
        json={
            "src_type": "step",
            "src_id": fix.id,
            "rel": "fixes",
            "dst_type": "issue",
            "dst_id": issue["id"],
        },
    )
    got = client.get(f"{base}/1").json()
    assert [f["title"] for f in got["fixed_by"]] == ["Drop duplicates"]
    # remove the affects link
    link_id = got["affects"][0]["link_id"]
    assert client.delete(f"{base}/1/affects/{link_id}").json()["affects"] == []
    assert client.delete(f"{base}/1/affects/{link_id}").status_code == 404
    assert client.get("/api/projects/priv/impact/issue/1").json()["total"] == 0


def test_issue_permissions(client, new_client, anon_client, login, setup, make_agent_token, db):
    login(client, setup["ana"])
    client.post("/api/projects/priv/issues", json={"title": "Private issue"})
    client.post("/api/projects/pub/issues", json={"title": "Public issue"})
    stranger = login(new_client(), setup["sam"])
    for c in (anon_client, stranger):
        assert c.get("/api/projects/priv/issues").status_code == 404
        assert c.get("/api/projects/priv/issues/1").status_code == 404
        assert c.patch("/api/projects/priv/issues/1", json={"status": "closed"}).status_code == 404
    # public: readable by all, writable by members only
    assert anon_client.get("/api/projects/pub/issues").json()["total"] == 1
    assert anon_client.get("/api/projects/pub/issues/1").json()["title"] == "Public issue"
    assert anon_client.post("/api/projects/pub/issues", json={"title": "x"}).status_code == 401
    assert stranger.post("/api/projects/pub/issues", json={"title": "x"}).status_code == 403
    viewer = login(new_client(), setup["vic"])
    assert viewer.patch("/api/projects/pub/issues/1", json={"status": "closed"}).status_code == 403
    # only owners delete
    editor = login(new_client(), setup["ed"])
    assert editor.delete("/api/projects/pub/issues/1").status_code == 403
    assert client.delete("/api/projects/pub/issues/1").status_code == 204
    assert client.get("/api/projects/pub/issues/1").status_code == 404
    # agent actor recorded on issue writes
    h = make_agent_token(setup["ed"])
    r = anon_client.post(
        "/api/projects/priv/issues", headers=h, json={"title": "Agent found a bug"}
    )
    assert r.status_code == 201
    assert r.json()["created_by"]["agent"]["id"] == h.agent_id
    anon_client.patch(
        f"/api/projects/priv/issues/{r.json()['number']}", headers=h, json={"status": "confirmed"}
    )
    db.rollback()  # end the read snapshot so we see the API writes
    ev = db.scalar(select(Event).where(Event.kind == "issue.confirmed"))
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == setup["ed"].id
