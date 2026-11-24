"""Module B (log): findings (shown as Results)."""

import pytest
from sqlalchemy import select

from cairn.models import Dataset, Event, Idea, Link, Run

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    add_member(p, vic, "viewer")
    who = actor_for(ana).creator_fields()
    run = Run(project_id=p.id, name="unet-a", **who)
    ds = Dataset(project_id=p.id, name="Snow", slug="snow", **who)
    idea = Idea(project_id=p.id, number=1, title="Use elevation", **who)
    db.add_all([run, ds, idea])
    db.commit()
    return {
        "ana": ana,
        "vic": vic,
        "out": out,
        "p": p,
        "pub": pub,
        "run": run,
        "ds": ds,
        "idea": idea,
    }


def test_share_result_composer_contract(client, login, setup, db):
    """The Home feed composer (module J) posts {title, body, status, evidence} and uses the result."""
    login(client, setup["ana"])
    r = client.post(
        "/api/projects/priv/findings",
        json={
            "title": "Elevation helps",
            "body": "RMSE drops by 10% with elevation as input. @Vic please check.",
            "status": "published",
            "evidence": [
                {"type": "run", "id": setup["run"].id},
                "dataset:snow",
                "idea:1",
            ],
        },
    )
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["title"] == "Elevation helps" and f["status"] == "published"
    assert {e["type"] for e in f["evidence"]} == {"run", "dataset", "idea"}
    assert all(e["link_id"] for e in f["evidence"])
    assert f["figures"] == [] and f["created_by"]["user"]["name"] == "Ana"
    links = db.scalars(select(Link).where(Link.rel == "evidence")).all()
    assert len(links) == 3 and all(lk.src_type == "finding" for lk in links)
    ev = db.scalar(select(Event).where(Event.kind == "finding.created"))
    assert ev.payload["body"].startswith("RMSE") and len(ev.payload["evidence"]) == 3
    # the run page lists the result
    d = client.get(f"/api/projects/priv/runs/{setup['run'].id}").json()
    assert [x["title"] for x in d["results"]] == ["Elevation helps"]
    # entity resolver gives the results URL
    info = client.get(f"/api/projects/priv/entities/finding/{f['id']}").json()
    assert info["url"].endswith(f"/results/{f['id']}")


def test_figures_and_filters(client, new_client, login, setup, make_user, add_member):
    login(client, setup["ana"])
    a = client.post(
        "/api/projects/priv/findings", json={"title": "A", "evidence": ["dataset:snow"]}
    ).json()
    b = client.post(
        "/api/projects/priv/findings",
        json={"title": "B", "status": "draft", "stage": "eval", "evidence": ["idea:1"]},
    ).json()
    # final round (decision D5): a person other than the author checks it, with a note
    ed = make_user("ed@example.org", "Ed")
    add_member(setup["p"], ed, "editor")
    other = login(new_client(), ed)
    r = other.patch(
        f"/api/projects/priv/findings/{b['id']}", json={"status": "checked", "check_note": "ok"}
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/api/projects/priv/attachments",
        data={"target_type": "finding", "target_id": a["id"], "caption": "Map"},
        files={"file": ("map.png", PNG, "image/png")},
    )
    assert r.status_code == 201, r.text
    got = client.get(f"/api/projects/priv/findings/{a['id']}").json()
    assert got["figures"][0]["caption"] == "Map"
    assert got["figures"][0]["url"].endswith("/download")
    url = "/api/projects/priv/findings"
    assert client.get(url).json()["total"] == 2
    assert [x["title"] for x in client.get(url, params={"has_figures": True}).json()["items"]] == [
        "A"
    ]
    assert [x["title"] for x in client.get(url, params={"has_figures": False}).json()["items"]] == [
        "B"
    ]
    assert client.get(url, params={"status": "checked"}).json()["total"] == 1
    assert client.get(url, params={"stage": "eval"}).json()["total"] == 1
    assert client.get(url, params={"evidence": "dataset:snow"}).json()["total"] == 1
    assert client.get(url, params={"evidence": "bad"}).status_code == 422
    assert client.get(url, params={"q": "b"}).json()["total"] == 1
    # delete removes figures too
    assert client.delete(f"{url}/{a['id']}").status_code == 204
    assert client.get(
        f"/api/projects/priv/attachments?target_type=finding&target_id={a['id']}"
    ).status_code in (200, 404)


def test_update_status_and_evidence(client, login, setup, db):
    login(client, setup["ana"])
    f = client.post("/api/projects/priv/findings", json={"title": "Claim"}).json()
    url = f"/api/projects/priv/findings/{f['id']}"
    # a result without evidence stays a draft (Lane 2 trust)
    r = client.patch(url, json={"status": "published", "body": "more"})
    assert r.status_code == 422 and "evidence" in r.json()["detail"]
    r = client.post(f"{url}/evidence", json={"type": "run", "id": setup["run"].id})
    assert [e["type"] for e in r.json()["evidence"]] == ["run"]
    r = client.patch(url, json={"status": "published", "body": "more"})
    assert r.status_code == 200 and r.json()["status"] == "published"
    ev = db.scalar(select(Event).where(Event.kind == "finding.published"))
    assert ev.payload["from"] == "draft"
    r = client.post(f"{url}/evidence", json=f"finding:{f['id']}")
    assert r.status_code == 422
    # published: a change needs a one-line reason ("Amend")
    r = client.patch(url, json={"evidence": ["idea:1"]})
    assert r.status_code == 409 and "reason" in r.json()["detail"]
    r = client.patch(url, json={"evidence": ["idea:1"], "amend_reason": "wrong run linked"})
    assert [e["type"] for e in r.json()["evidence"]] == ["idea"]
    # the last evidence of a shared result stays
    assert client.delete(f"{url}/evidence/idea/1?reason=x").status_code == 422
    assert client.patch(url, json={"status": "draft", "amend_reason": "redo"}).status_code == 200
    r = client.delete(f"{url}/evidence/idea/1")
    assert r.status_code == 200 and r.json()["evidence"] == []
    assert client.delete(f"{url}/evidence/idea/1").status_code == 404
    # no-op patch: no event
    db.rollback()
    n = len(db.scalars(select(Event)).all())
    client.patch(url, json={"title": "Claim"})
    db.rollback()
    assert len(db.scalars(select(Event)).all()) == n


def test_permissions_and_agent(client, new_client, anon_client, login, setup, make_agent_token, db):
    login(client, setup["ana"])
    f = client.post("/api/projects/priv/findings", json={"title": "Private claim"}).json()
    url = "/api/projects/priv/findings"
    vc = login(new_client(), setup["vic"])
    assert vc.get(f"{url}/{f['id']}").status_code == 200
    assert vc.post(url, json={"title": "x"}).status_code == 403
    assert vc.patch(f"{url}/{f['id']}", json={"title": "x"}).status_code == 403
    oc = login(new_client(), setup["out"])
    assert oc.get(f"{url}/{f['id']}").status_code == 404
    assert anon_client.get(url).status_code == 404
    pf = client.post("/api/projects/pub/findings", json={"title": "Open claim"}).json()
    assert anon_client.get(f"/api/projects/pub/findings/{pf['id']}").status_code == 200
    assert anon_client.post("/api/projects/pub/findings", json={"title": "x"}).status_code == 401
    # a result of another project is not found here
    assert client.get(f"{url}/{pf['id']}").status_code == 404
    # evidence must be in the same project
    r = client.post("/api/projects/pub/findings", json={"title": "x", "evidence": ["dataset:snow"]})
    assert r.status_code == 422
    h = make_agent_token(setup["ana"], agent_name="codex", kind="codex")
    r = anon_client.post(url, headers=h, json={"title": "Agent claim"})
    assert r.status_code == 201 and r.json()["created_by"]["agent"]["name"] == "codex"
    ev = db.scalar(select(Event).where(Event.entity_id == r.json()["id"]))
    assert ev.actor_agent_id == h.agent_id
