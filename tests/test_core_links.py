from datetime import date

import pytest

from cairn.links import LinkError, Ref, add_link, impact, links_of
from cairn.models import Dataset, Decision, Doc, Finding, Issue, Run, Step


@pytest.fixture
def lineage(db, make_user, make_project, actor_for):
    """raw -> clean (derived) -> step -> features -> run; finding uses run; doc mentions features."""
    ana = make_user("ana@example.org")
    p = make_project(ana, slug="p1")
    a = actor_for(ana)
    c = a.creator_fields()
    raw = Dataset(project_id=p.id, name="Raw snow", slug="raw", **c)
    clean = Dataset(project_id=p.id, name="Clean snow", slug="clean", **c)
    feats = Dataset(project_id=p.id, name="Features", slug="features", **c)
    other = Dataset(project_id=p.id, name="Unrelated", slug="other", **c)
    step = Step(project_id=p.id, title="Make features", stage="data", **c)
    run = Run(project_id=p.id, name="unet-01", **c)
    finding = Finding(project_id=p.id, title="U-Net beats bilinear", **c)
    doc = Doc(project_id=p.id, title="Paper draft", slug="paper-draft", **c)
    decision = Decision(
        project_id=p.id, number=1, title="Use 1 km grid", decided_on=date(2026, 1, 1), **c
    )
    issue = Issue(project_id=p.id, number=1, title="Raw snow has wrong units", **c)
    db.add_all([raw, clean, feats, other, step, run, finding, doc, decision, issue])
    db.flush()
    add_link(db, p.id, a, ("dataset", clean.id), "derived_from", ("dataset", raw.id))
    add_link(db, p.id, a, ("step", step.id), "derived_from", ("dataset", clean.id))
    add_link(db, p.id, a, ("dataset", feats.id), "produced_by", ("step", step.id))
    add_link(db, p.id, a, ("run", run.id), "derived_from", ("dataset", feats.id))
    add_link(db, p.id, a, ("finding", finding.id), "evidence", ("run", run.id))
    add_link(db, p.id, a, ("doc", doc.id), "mentions", ("dataset", feats.id))
    add_link(db, p.id, a, ("decision", decision.id), "mentions", ("dataset", other.id))
    add_link(db, p.id, a, ("issue", issue.id), "affects", ("dataset", raw.id))
    db.commit()
    return locals()


def test_add_link_is_idempotent_and_validated(db, lineage):
    p, a, raw, clean = lineage["p"], lineage["a"], lineage["raw"], lineage["clean"]
    again = add_link(db, p.id, a, ("dataset", clean.id), "derived_from", ("dataset", raw.id))
    assert links_of(db, ("dataset", clean.id))["outgoing"] == [again]
    with pytest.raises(LinkError):
        add_link(db, p.id, a, ("dataset", raw.id), "eats", ("dataset", clean.id))
    with pytest.raises(LinkError):
        add_link(db, p.id, a, ("dataset", raw.id), "relates", ("dataset", raw.id))
    with pytest.raises(LinkError):
        add_link(db, p.id, a, ("spaceship", "x"), "relates", ("dataset", raw.id))
    assert len(links_of(db, ("dataset", raw.id))["incoming"]) == 2


def test_impact_multi_level(db, lineage):
    p, issue = lineage["p"], lineage["issue"]
    items = impact(db, Ref("issue", issue.id), p)
    got = {(i.ref.type, i.title): i for i in items}
    assert ("dataset", "Raw snow") in got and got[("dataset", "Raw snow")].depth == 1
    assert got[("dataset", "Clean snow")].depth == 2
    assert got[("step", "Make features")].depth == 3
    assert got[("dataset", "Features")].depth == 4
    assert got[("run", "unet-01")].depth == 5
    assert got[("finding", "U-Net beats bilinear")].via == "evidence"
    assert got[("doc", "Paper draft")].via == "mentions"
    assert ("dataset", "Unrelated") not in got
    assert ("decision", "D1 Use 1 km grid") not in got
    run_item = got[("run", "unet-01")]
    assert [r.type for r in run_item.path] == [
        "issue",
        "dataset",
        "dataset",
        "step",
        "dataset",
        "run",
    ]
    assert run_item.url == f"/p/p1/runs/{lineage['run'].id}"


def test_impact_of_a_dataset_excludes_itself(db, lineage):
    items = impact(db, ("dataset", lineage["feats"].id), lineage["p"])
    types = {i.ref.type for i in items}
    assert types == {"run", "finding", "doc"}


def test_links_api(client, lineage, login, new_client, make_user, add_member):
    login(client, lineage["ana"])
    raw, other = lineage["raw"], lineage["other"]
    r = client.post(
        "/api/projects/p1/links",
        json={
            "src_type": "dataset",
            "src_id": "other",
            "rel": "relates",
            "dst_type": "dataset",
            "dst_id": raw.id,
            "note": "same source",
        },
    )
    assert r.status_code == 201, r.text
    link = r.json()
    assert link["src"]["title"] == "Unrelated" and link["dst"]["url"] == f"/p/p1/datasets/{raw.id}"
    assert link["src"]["id"] == other.id  # slug was resolved to id
    lo = client.get(f"/api/projects/p1/links?type=dataset&id={raw.id}").json()
    assert {x["rel"] for x in lo["incoming"]} == {"derived_from", "affects", "relates"}
    assert (
        client.post(
            "/api/projects/p1/links",
            json={
                "src_type": "dataset",
                "src_id": "missing",
                "rel": "relates",
                "dst_type": "dataset",
                "dst_id": raw.id,
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/projects/p1/links",
            json={
                "src_type": "dataset",
                "src_id": raw.id,
                "rel": "bad",
                "dst_type": "dataset",
                "dst_id": raw.id,
            },
        ).status_code
        == 422
    )
    viewer = make_user("v@example.org")
    add_member(lineage["p"], viewer, "viewer")
    vc = login(new_client(), viewer)
    assert vc.delete(f"/api/projects/p1/links/{link['id']}").status_code == 403
    assert client.delete(f"/api/projects/p1/links/{link['id']}").status_code == 204
    kinds = [e["kind"] for e in client.get("/api/projects/p1/events?kind=link.").json()["items"]]
    assert kinds[:2] == ["link.removed", "link.added"]


def test_impact_api(client, lineage, login):
    login(client, lineage["ana"])
    r = client.get("/api/projects/p1/impact/issue/1").json()  # issue by number
    assert r["total"] == 7
    assert r["items"][0]["depth"] == 1
    assert client.get("/api/projects/p1/impact/issue/99").status_code == 404


def test_graph_api(client, lineage, login):
    login(client, lineage["ana"])
    g = client.get("/api/projects/p1/graph").json()
    assert len(g["edges"]) == 8
    assert {n["type"] for n in g["nodes"]} >= {"dataset", "step", "run", "finding", "doc", "issue"}
    lin = client.get("/api/projects/p1/graph?rels=derived_from,produced_by").json()
    assert {e["rel"] for e in lin["edges"]} == {"derived_from", "produced_by"}
    focus = client.get(f"/api/projects/p1/graph?focus=run:{lineage['run'].id}&depth=1").json()
    assert {n["title"] for n in focus["nodes"]} == {"unet-01", "Features", "U-Net beats bilinear"}
