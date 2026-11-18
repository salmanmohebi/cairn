"""Regression: [[wikilinks]] in results, steps, runs, issues and datasets create `mentions` links
(SPEC §3), on create and on edit, through the REST API."""

import pytest
from sqlalchemy import select

from cairn.models import Link, Run


@pytest.fixture
def setup(db, make_user, make_project, actor_for):
    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, "private", slug="wl")
    run = Run(project_id=p.id, name="unet-b", **actor_for(ana).creator_fields())
    db.add(run)
    db.commit()
    return {"ana": ana, "p": p, "run": run}


def _mentions(db, src_type: str, src_id: str) -> set[tuple[str, str]]:
    db.rollback()  # end the read snapshot so we see the API writes
    rows = db.scalars(
        select(Link).where(Link.src_type == src_type, Link.src_id == src_id, Link.rel == "mentions")
    )
    return {(lk.dst_type, lk.dst_id) for lk in rows}


def test_wikilinks_create_mentions_everywhere(client, login, setup, db):
    login(client, setup["ana"])
    run_ref = ("run", setup["run"].id)
    base = "/api/projects/wl"

    r = client.post(
        f"{base}/findings",
        json={
            "title": "Bigger U-Net lowers RMSE",
            "body": "see [[run:unet-b]]",
            "evidence": [f"run:{setup['run'].id}"],
        },
    )
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    assert _mentions(db, "finding", fid) == {run_ref}

    r = client.post(f"{base}/steps", json={"title": "Make a map", "why": "after [[run:unet-b]]"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert _mentions(db, "step", sid) == {run_ref}

    r = client.post(f"{base}/runs", json={"name": "unet-c", "intent": "beat [[run:unet-b]]"})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert _mentions(db, "run", rid) == {run_ref}

    r = client.post(f"{base}/issues", json={"title": "Bad tiles", "body": "in [[run:unet-b]]"})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    assert _mentions(db, "issue", iid) == {run_ref}

    r = client.post(f"{base}/datasets", json={"name": "Tiles", "description": "[[run:unet-b]]"})
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    assert _mentions(db, "dataset", did) == {run_ref}

    # the run shows the backlinks
    r = client.get(
        f"{base}/links", params={"type": "run", "id": setup["run"].id, "rel": "mentions"}
    )
    assert r.status_code == 200, r.text
    assert {x["src"]["type"] for x in r.json()["incoming"]} == {
        "finding",
        "step",
        "run",
        "issue",
        "dataset",
    }

    # edits: removing the wikilink removes the auto link, adding one adds it
    assert client.patch(f"{base}/findings/{fid}", json={"body": "no link"}).status_code == 200
    assert _mentions(db, "finding", fid) == set()
    r = client.patch(f"{base}/steps/{sid}", json={"how": "with [[run:unet-c]]"})
    assert r.status_code == 200, r.text
    assert _mentions(db, "step", sid) == {run_ref, ("run", rid)}
    assert client.patch(f"{base}/runs/{rid}", json={"intent": "plain"}).status_code == 200
    assert _mentions(db, "run", rid) == set()
    num = client.get(f"{base}/issues/{iid}").json()["number"]
    r = client.patch(f"{base}/issues/{num}", json={"workaround": "use [[run:unet-c]]"})
    assert r.status_code == 200, r.text
    assert _mentions(db, "issue", iid) == {run_ref, ("run", rid)}
    r = client.patch(f"{base}/datasets/{did}", json={"description": "now [[run:unet-c]]"})
    assert r.status_code == 200, r.text
    assert _mentions(db, "dataset", did) == {("run", rid)}


def test_bad_wikilink_never_blocks_the_write(client, login, setup):
    login(client, setup["ana"])
    r = client.post(
        "/api/projects/wl/findings", json={"title": "x", "body": "[[run:does-not-exist]] [[]]"}
    )
    assert r.status_code == 201, r.text
