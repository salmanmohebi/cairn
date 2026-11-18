"""Module E: papers, suggestions and radar API (no network: http_get is replaced)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from cairn import metadata_fetch as mf
from cairn import radar
from cairn.db import utcnow
from cairn.models.core import Event
from cairn.models.lit import RadarQuery, Suggestion
from test_lit_fetch import CROSSREF, OPENALEX_WORK, FakeHttp, arxiv_xml


@pytest.fixture(autouse=True)
def http(monkeypatch: pytest.MonkeyPatch) -> FakeHttp:
    fake = FakeHttp()
    monkeypatch.setattr(mf, "http_get", fake)
    return fake


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.com", "Olga")


@pytest.fixture
def proj(make_project, owner):
    return make_project(owner, slug="snow")


@pytest.fixture
def oc(client, login, owner):
    """Client logged in as the project owner."""
    return login(client, owner)


def P(path: str = "") -> str:
    return f"/api/projects/snow{path}"


def add(c, **body):
    body.setdefault("title", "A Paper About Snow")
    return c.post(P("/papers"), json=body)


def events(db, kind: str) -> list[Event]:
    db.rollback()  # end the old read snapshot
    return list(db.scalars(select(Event).where(Event.kind == kind).order_by(Event.seq)))


# --------------------------------------------------------------------------- papers


def test_paper_crud_events_and_search(oc, proj, db) -> None:
    r = add(
        oc,
        title="Snow Cover Downscaling",
        authors="Ada Example; Ben Sample",
        year=2024,
        tags=["Snow", " downscaling ", "snow"],
        why="Baseline for our model.",
        url="https://example.com/p",
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["authors"] == ["Ada Example", "Ben Sample"]
    assert p["tags"] == ["snow", "downscaling"]
    assert p["status"] == "to_read"
    assert p["created_by"]["user"]["name"] == "Olga"
    assert events(db, "paper.added")[0].entity_id == p["id"]

    r = oc.patch(P(f"/papers/{p['id']}"), json={"status": "read"})
    assert r.status_code == 200 and r.json()["status"] == "read"
    ev = events(db, "paper.updated")[-1]
    assert ev.summary == 'Marked paper "Snow Cover Downscaling" as read'
    assert ev.payload["status"] == {"from": "to_read", "to": "read"}

    r = oc.patch(P(f"/papers/{p['id']}"), json={"notes": "Uses **glacier** masks."})
    assert r.status_code == 200
    hits = oc.get(P("/search"), params={"q": "glacier"}).json()
    hit_ids = [h["id"] for h in (hits["items"] if isinstance(hits, dict) else hits)]
    assert p["id"] in hit_ids

    # no change -> no event
    n = len(events(db, "paper.updated"))
    oc.patch(P(f"/papers/{p['id']}"), json={"status": "read"})
    assert len(events(db, "paper.updated")) == n

    r = oc.get(P(f"/papers/{p['id']}"))
    assert r.status_code == 200 and r.json()["backlinks"] == []

    assert oc.delete(P(f"/papers/{p['id']}")).status_code == 204
    assert oc.get(P(f"/papers/{p['id']}")).status_code == 404
    assert events(db, "paper.deleted")


def test_paper_validation(oc, proj) -> None:
    assert add(oc, title="").status_code == 422
    assert add(oc, url="javascript:alert(1)").status_code == 422
    assert add(oc, status="nope").status_code == 422
    r = add(oc)
    assert oc.patch(P(f"/papers/{r.json()['id']}"), json={"title": ""}).status_code == 422


def test_paper_duplicates(oc, proj) -> None:
    a = add(oc, title="Snow Maps", arxiv_id="arXiv:2401.01234v2").json()
    assert a["arxiv_id"] == "2401.01234"
    r = add(oc, title="Other title", arxiv_id="2401.01234")
    assert r.status_code == 409
    assert r.json()["existing_id"] == a["id"] and r.json()["existing_type"] == "paper"
    assert add(oc, title="snow maps!").status_code == 409  # same normalized title
    b = add(oc, title="Glacier Lakes Survey", doi="https://doi.org/10.1/ABC").json()
    assert b["doi"] == "10.1/abc"
    assert add(oc, title="Different", doi="10.1/abc").status_code == 409
    r = oc.patch(P(f"/papers/{b['id']}"), json={"arxiv_id": "2401.01234"})
    assert r.status_code == 409


def test_paper_list_filters_and_facets(oc, proj) -> None:
    add(oc, title="Alpha Snow Paper", tags=["snow", "ml"], status="read", year=2020)
    add(oc, title="Beta Ice Paper", tags=["ice"], year=2024, authors=["Zed Writer"])
    add(oc, title="Gamma Snow Study", tags=["snow"], status="used", abstract="radar data")
    add(oc, title="Delta Tag Test", tags=["ü_tag%"])

    def titles(**params):
        r = oc.get(P("/papers"), params=params)
        assert r.status_code == 200, r.text
        return [p["title"] for p in r.json()["items"]]

    assert set(titles(tag="snow")) == {"Alpha Snow Paper", "Gamma Snow Study"}
    assert titles(tag="snow,ml") == ["Alpha Snow Paper"]
    assert titles(tag="ü_tag%") == ["Delta Tag Test"]
    assert titles(tag="_") == []
    assert titles(status="used") == ["Gamma Snow Study"]
    assert set(titles(status="read,used")) == {"Alpha Snow Paper", "Gamma Snow Study"}
    assert titles(q="zed") == ["Beta Ice Paper"]
    assert titles(q="radar") == ["Gamma Snow Study"]
    assert titles(sort="year")[:2] == ["Beta Ice Paper", "Alpha Snow Paper"]
    assert titles(sort="title")[0] == "Alpha Snow Paper"
    assert oc.get(P("/papers"), params={"status": "bad"}).status_code == 422
    r = oc.get(P("/papers"), params={"limit": 2})
    assert r.json()["total"] == 4 and len(r.json()["items"]) == 2

    f = oc.get(P("/papers/facets")).json()
    assert f["total"] == 4
    assert f["statuses"]["to_read"] == 2 and f["statuses"]["used"] == 1
    assert f["tags"][0] == {"tag": "snow", "count": 2}


def test_add_by_identifier_fetches(oc, proj, http, db) -> None:
    http.add(mf.ARXIV_API, arxiv_xml())
    r = oc.post(
        P("/papers"), json={"identifier": "https://arxiv.org/abs/2401.01234", "tags": ["x"]}
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["title"] == "Snow Downscaling with Diffusion"
    assert p["arxiv_id"] == "2401.01234" and p["tags"] == ["x"]
    # given fields win over fetched ones
    http.add(mf.CROSSREF_API, CROSSREF)
    r = oc.post(P("/papers"), json={"identifier": "10.5555/alpine.1", "venue": "My venue"})
    assert r.status_code == 201
    assert r.json()["venue"] == "My venue"
    assert r.json()["title"] == "Alpine Snow Maps from Satellites"


def test_add_by_identifier_failure_needs_title(oc, proj, http) -> None:
    r = oc.post(P("/papers"), json={"identifier": "https://example.com/x"})
    assert r.status_code == 422
    assert "title" in r.json()["detail"].lower()
    r = oc.post(P("/papers"), json={"identifier": "https://example.com/x", "title": "By hand"})
    assert r.status_code == 201
    assert http.calls == []


def test_lookup(oc, proj, http, make_user, add_member, login, new_client) -> None:
    http.add(mf.ARXIV_API, arxiv_xml())
    r = oc.get(P("/papers/lookup"), params={"q": "2401.01234"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["kind"] == "arxiv" and body["source"] == "arxiv"
    assert body["meta"]["title"] == "Snow Downscaling with Diffusion"
    assert body["existing_paper_id"] is None
    pid = oc.post(
        P("/papers"),
        json={"title": body["meta"]["title"], **{k: body["meta"][k] for k in ("arxiv_id", "doi")}},
    ).json()["id"]
    body = oc.get(P("/papers/lookup"), params={"q": "2401.01234v3"}).json()
    assert body["existing_paper_id"] == pid

    http.routes.clear()
    body = oc.get(P("/papers/lookup"), params={"q": "10.9/zzz"}).json()
    assert body["ok"] is False and body["meta"]["doi"] == "10.9/zzz" and body["error"]

    viewer = make_user("v@example.com")
    add_member(proj, viewer, "viewer")
    vc = login(new_client(), viewer)
    assert vc.get(P("/papers/lookup"), params={"q": "x"}).status_code == 403


def test_backlinks(oc, proj, db) -> None:
    a = add(oc, title="Paper One Here").json()
    b = add(oc, title="Paper Two Here").json()
    r = oc.post(
        P("/links"),
        json={
            "src_type": "paper",
            "src_id": b["id"],
            "rel": "mentions",
            "dst_type": "paper",
            "dst_id": a["id"],
        },
    )
    assert r.status_code in (200, 201), r.text
    bl = oc.get(P(f"/papers/{a['id']}")).json()["backlinks"]
    assert len(bl) == 1
    assert bl[0]["direction"] == "incoming" and bl[0]["rel"] == "mentions"
    assert bl[0]["entity"]["title"] == "Paper Two Here"
    assert bl[0]["entity"]["url"] == f"/p/snow/literature/{b['id']}"


# --------------------------------------------------------------------------- permissions


def test_permissions(
    oc, proj, make_user, add_member, login, new_client, make_agent_token, make_user_token
) -> None:
    pid = add(oc).json()["id"]
    viewer = make_user("viewer@example.com")
    add_member(proj, viewer, "viewer")
    vc = login(new_client(), viewer)
    assert vc.get(P("/papers")).status_code == 200
    assert vc.get(P(f"/papers/{pid}")).status_code == 200
    assert add(vc, title="Nope").status_code == 403
    assert vc.patch(P(f"/papers/{pid}"), json={"status": "read"}).status_code == 403
    assert vc.delete(P(f"/papers/{pid}")).status_code == 403
    assert vc.post(P("/suggestions"), json={"title": "Nope paper"}).status_code == 403
    assert vc.post(P("/radar"), json={"query": "snow"}).status_code == 403

    outsider = login(new_client(), make_user("out@example.com"))
    for path in ("/papers", f"/papers/{pid}", "/suggestions", "/radar", "/papers/facets"):
        assert outsider.get(P(path)).status_code == 404, path
    assert add(outsider).status_code == 404

    anon = new_client()
    assert anon.get(P("/papers")).status_code == 404
    assert add(anon).status_code == 404

    # an editor can write
    editor = make_user("editor@example.com")
    add_member(proj, editor, "editor")
    ec = new_client()
    h = make_user_token(editor)
    assert ec.post(P("/papers"), json={"title": "Editor Paper Title"}, headers=h).status_code == 201


def test_read_only_token(oc, proj, owner, new_client, make_agent_token) -> None:
    ro = make_agent_token(owner, scopes=("read",))
    c = new_client()
    assert c.get(P("/papers"), headers=ro).status_code == 200
    assert c.post(P("/papers"), json={"title": "X paper"}, headers=ro).status_code == 403


def test_public_project_read_anonymously(
    make_user, make_project, login, client, new_client
) -> None:
    u = make_user("pub@example.com")
    make_project(u, visibility="public", slug="open")
    login(client, u)
    r = client.post("/api/projects/open/papers", json={"title": "Open Paper Title"})
    assert r.status_code == 201
    pid = r.json()["id"]
    client.post("/api/projects/open/radar", json={"query": "open snow"})
    anon = new_client()
    assert anon.get("/api/projects/open/papers").json()["total"] == 1
    assert anon.get(f"/api/projects/open/papers/{pid}").status_code == 200
    assert anon.get("/api/projects/open/suggestions").status_code == 200
    assert anon.get("/api/projects/open/radar").json()["total"] == 1
    assert anon.post("/api/projects/open/papers", json={"title": "No"}).status_code == 401
    assert anon.get("/api/projects/open/papers/lookup", params={"q": "x"}).status_code == 401
    rq = anon.get("/api/projects/open/radar").json()["items"][0]
    assert anon.post(f"/api/projects/open/radar/{rq['id']}/run").status_code == 401


def test_agent_actor_recorded(proj, owner, new_client, make_agent_token, db) -> None:
    h = make_agent_token(owner)
    c = new_client()
    r = c.post(P("/papers"), json={"title": "Agent Added Paper"}, headers=h)
    assert r.status_code == 201
    assert r.json()["created_by"]["agent"]["name"] == "claude-code"
    assert r.json()["created_by"]["user"]["name"] == "Olga"
    ev = events(db, "paper.added")[-1]
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == owner.id

    r = c.post(
        P("/suggestions"),
        json={"title": "Agent Suggested Paper", "reason": "Close to our task", "score": 0.8},
        headers=h,
    )
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["source"] == "agent" and s["status"] == "pending" and s["score"] == 0.8
    ev = events(db, "paper.suggested")[-1]
    assert ev.actor_agent_id == h.agent_id and ev.entity_type == "suggestion"


# --------------------------------------------------------------------------- suggestions


def test_suggestion_accept_reject_reopen(oc, proj, db, owner) -> None:
    s1 = oc.post(
        P("/suggestions"),
        json={"title": "Snow Suggestion One", "reason": "Looks useful", "arxiv_id": "2402.00001"},
    ).json()
    assert s1["source"] == "user"
    s2 = oc.post(P("/suggestions"), json={"title": "Snow Suggestion Two"}).json()

    # dedupe against pending suggestions
    r = oc.post(P("/suggestions"), json={"title": "Other", "arxiv_id": "2402.00001v2"})
    assert r.status_code == 409 and r.json()["existing_type"] == "suggestion"

    r = oc.post(P(f"/suggestions/{s1['id']}/accept"), json={"tags": ["snow"], "why": "Baseline"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True
    assert body["paper"]["title"] == "Snow Suggestion One"
    assert body["paper"]["tags"] == ["snow"] and body["paper"]["why"] == "Baseline"
    assert body["suggestion"]["status"] == "accepted"
    assert body["suggestion"]["paper_id"] == body["paper"]["id"]
    assert body["suggestion"]["decided_by"]["name"] == "Olga"
    assert events(db, "suggestion.accepted") and events(db, "paper.added")
    detail = oc.get(P(f"/papers/{body['paper']['id']}")).json()
    assert detail["from_suggestion"]["id"] == s1["id"]

    # accept twice -> 409; suggesting the same paper now hits the library
    assert oc.post(P(f"/suggestions/{s1['id']}/accept")).status_code == 409
    r = oc.post(P("/suggestions"), json={"title": "x", "arxiv_id": "2402.00001"})
    assert r.status_code == 409 and r.json()["existing_type"] == "paper"

    r = oc.post(P(f"/suggestions/{s2['id']}/reject"), json={"reason": "Off topic"})
    assert r.status_code == 200
    assert r.json()["status"] == "rejected" and r.json()["decision_note"] == "Off topic"
    assert events(db, "suggestion.rejected")[-1].payload["reason"] == "Off topic"
    assert oc.post(P(f"/suggestions/{s2['id']}/reject")).status_code == 409

    lst = oc.get(P("/suggestions")).json()
    assert lst["total"] == 0
    assert oc.get(P("/suggestions"), params={"status": "rejected"}).json()["total"] == 1
    assert oc.get(P("/suggestions"), params={"status": "all"}).json()["total"] == 2

    r = oc.post(P(f"/suggestions/{s2['id']}/reopen"))
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert oc.post(P(f"/suggestions/{s1['id']}/reopen")).status_code == 409


def test_accept_when_paper_already_exists_links_it(oc, proj) -> None:
    s = oc.post(P("/suggestions"), json={"title": "Shared Title Paper", "doi": "10.1/dup"}).json()
    p = add(oc, title="Shared Title Paper (preprint)", doi="10.1/DUP").json()
    r = oc.post(P(f"/suggestions/{s['id']}/accept"))
    assert r.status_code == 200
    assert r.json()["created"] is False and r.json()["paper"]["id"] == p["id"]
    assert oc.get(P("/papers")).json()["total"] == 1


def test_suggestion_by_identifier(oc, proj, http) -> None:
    http.add(mf.OPENALEX_API, OPENALEX_WORK)
    http.add(mf.CROSSREF_API, "{}", status=404)
    r = oc.post(P("/suggestions"), json={"identifier": "10.5555/alpine.1", "reason": "Data source"})
    assert r.status_code == 201, r.text
    assert r.json()["title"] == "Alpine Snow Maps from Satellites"


def test_suggestions_sorted_by_score(oc, proj) -> None:
    oc.post(P("/suggestions"), json={"title": "Low score paper", "score": 0.1})
    oc.post(P("/suggestions"), json={"title": "No score paper"})
    oc.post(P("/suggestions"), json={"title": "High score paper", "score": 0.9})
    items = oc.get(P("/suggestions")).json()["items"]
    assert [i["title"] for i in items] == ["High score paper", "Low score paper", "No score paper"]
    assert oc.post(P("/suggestions"), json={"title": "Bad score", "score": 3}).status_code == 422


# --------------------------------------------------------------------------- radar


def test_radar_crud_and_run(oc, proj, http, db) -> None:
    r = oc.post(
        P("/radar"),
        json={"query": "snow downscaling", "sources": ["arxiv", "openalex"], "interval_days": 3},
    )
    assert r.status_code == 201, r.text
    rq = r.json()
    assert rq["active"] and rq["last_run_at"] is None and rq["found_count"] == 0
    assert oc.post(P("/radar"), json={"query": "x y", "sources": []}).status_code == 422
    assert oc.post(P("/radar"), json={"query": "x y", "sources": ["google"]}).status_code == 422

    # a paper we already have, so the radar must skip it
    add(oc, title="Alpine Snow Maps from Satellites", doi="10.5555/alpine.1")
    recent = (utcnow() - timedelta(days=1)).date().isoformat()
    feed = arxiv_xml(aid="2401.05555", title="Snow Downscaling at Scale", published=recent)
    old = arxiv_xml(aid="2001.00001", title="Very Old Snow Paper", published="2020-01-01")
    http.add(mf.ARXIV_API, feed.replace("</feed>", old.split("<feed", 1)[1].split(">", 1)[1]))
    http.add(
        mf.OPENALEX_API,
        {
            "results": [
                OPENALEX_WORK,
                {**OPENALEX_WORK, "title": "Snow Lines", "doi": None, "publication_date": recent},
            ]
        },
    )

    r = oc.post(P(f"/radar/{rq['id']}/run"))
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["added"] == 2  # arXiv new + "Snow Lines"; old arXiv one filtered by date
    assert run["duplicates"] == 1  # Alpine Snow Maps is already a paper
    assert run["errors"] == []
    assert run["query"]["last_run_at"] is not None
    assert run["query"]["pending_count"] == 2
    ev = events(db, "radar.ran")[-1]
    assert ev.payload["added"] == 2 and ev.actor_user_id is not None

    sugg = oc.get(P("/suggestions"), params={"source": "radar"}).json()["items"]
    assert {s["title"] for s in sugg} == {"Snow Downscaling at Scale", "Snow Lines"}
    assert all(s["radar_query"] == "snow downscaling" and s["score"] is not None for s in sugg)
    assert "Radar query" in sugg[0]["reason"]

    # rejecting one: a second run must not bring it back
    oc.post(P(f"/suggestions/{sugg[0]['id']}/reject"), json={"reason": "no"})
    r = oc.post(P(f"/radar/{rq['id']}/run")).json()
    assert r["added"] == 0 and r["duplicates"] >= 3

    # one source failing is reported, the other still works
    http.routes.clear()
    http.add(mf.ARXIV_API, "oops", status=500)
    http.add(
        mf.OPENALEX_API, {"results": [{**OPENALEX_WORK, "title": "Fresh Snow Result", "doi": None}]}
    )
    r = oc.post(P(f"/radar/{rq['id']}/run")).json()
    assert r["added"] == 1 and len(r["errors"]) == 1 and "arXiv" in r["errors"][0]

    r = oc.patch(P(f"/radar/{rq['id']}"), json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False and r.json()["next_run_at"] is None
    assert events(db, "radar.updated")[-1].summary.startswith("Paused")
    assert oc.delete(P(f"/radar/{rq['id']}")).status_code == 204
    assert oc.get(P("/radar")).json()["total"] == 0
    # suggestions stay, without the query
    assert (
        oc.get(P("/suggestions"), params={"source": "radar", "status": "all"}).json()["total"] == 3
    )


def test_radar_status(oc, proj) -> None:
    body = oc.get(P("/radar/status")).json()
    assert body["scheduler_enabled"] is False  # tests turn background jobs off


def test_scheduled_run_due_queries(oc, proj, http, db) -> None:
    rq = oc.post(P("/radar"), json={"query": "glacier", "sources": ["openalex"]}).json()
    paused = oc.post(
        P("/radar"), json={"query": "paused one", "sources": ["openalex"], "active": False}
    ).json()
    http.add(
        mf.OPENALEX_API, {"results": [{**OPENALEX_WORK, "title": "Glacier Paper", "doi": None}]}
    )
    done = radar.run_due_queries()
    assert set(done) == {rq["id"]} and done[rq["id"]].added == 1
    ev = events(db, "radar.ran")[-1]
    assert ev.actor_user_id is None and ev.payload["scheduled"] is True
    # not due again until interval_days passed
    assert radar.run_due_queries() == {}
    db.rollback()
    row = db.get(RadarQuery, rq["id"])
    assert radar.is_due(row, utcnow() + timedelta(days=8))
    assert paused["id"] not in done
    s = db.scalar(select(Suggestion).where(Suggestion.title == "Glacier Paper"))
    assert s.source == "radar" and s.radar_query_id == rq["id"] and s.created_by_user_id is None


def test_scheduler_only_when_enabled(monkeypatch, settings) -> None:
    import asyncio

    monkeypatch.delenv("CAIRN_RADAR_ENABLED", raising=False)
    assert radar.radar_enabled(settings) is False
    enabled = settings.model_copy(update={"radar_enabled": True})
    assert radar.radar_enabled(enabled) is False  # background jobs are off in tests
    on = settings.model_copy(update={"background_jobs": True, "radar_enabled": True})
    assert radar.radar_enabled(on) is True
    monkeypatch.setenv("CAIRN_RADAR_ENABLED", "true")
    assert radar.radar_enabled(None) is True  # without settings the env var is read

    async def go() -> None:
        async with radar.scheduler(on) as task:
            assert task is not None and not task.done()
        assert task.cancelled() or task.done()
        async with radar.scheduler(settings) as task2:
            assert task2 is None

    asyncio.run(go())


def test_radar_query_from_other_project_is_404(oc, proj, make_project, owner) -> None:
    make_project(owner, slug="other")
    rq = oc.post("/api/projects/other/radar", json={"query": "other q"}).json()
    assert oc.post(P(f"/radar/{rq['id']}/run")).status_code == 404
    assert oc.patch(P(f"/radar/{rq['id']}"), json={"active": False}).status_code == 404
    s = oc.post(
        "/api/projects/other/suggestions", json={"title": "Other project suggestion"}
    ).json()
    assert oc.post(P(f"/suggestions/{s['id']}/accept")).status_code == 404


def test_events_chain_still_valid(oc, proj, db) -> None:
    pid = add(oc).json()["id"]
    oc.patch(P(f"/papers/{pid}"), json={"tags": ["a"]})
    r = oc.get(P("/events/verify"))
    assert r.status_code == 200 and r.json()["ok"] is True
    assert json.dumps(r.json())


def test_radar_skips_results_without_query_words(oc, proj, http) -> None:
    rq = oc.post(P("/radar"), json={"query": "glacier lakes", "sources": ["openalex"]}).json()
    off_topic = {
        **OPENALEX_WORK,
        "title": "Bicycle Robots",
        "doi": None,
        "abstract_inverted_index": None,
    }
    on_topic = {**OPENALEX_WORK, "title": "Glacier Lakes Atlas", "doi": None}
    http.add(mf.OPENALEX_API, {"results": [off_topic, on_topic]})
    r = oc.post(P(f"/radar/{rq['id']}/run")).json()
    assert r["added"] == 1 and r["not_relevant"] == 1
    assert r["query"]["last_result"]["not_relevant"] == 1


def test_wikilinks_in_notes_make_mentions(oc, proj) -> None:
    a = add(oc, title="Target Paper Here").json()
    b = add(oc, title="Source Paper Here", why=f"Builds on [[paper:{a['id']}]].").json()
    bl = oc.get(P(f"/papers/{a['id']}")).json()["backlinks"]
    assert [x["entity"]["id"] for x in bl] == [b["id"]] and bl[0]["rel"] == "mentions"
    oc.patch(P(f"/papers/{b['id']}"), json={"why": "No link now."})
    assert oc.get(P(f"/papers/{a['id']}")).json()["backlinks"] == []
