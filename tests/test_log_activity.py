"""Module B (log): the timeline (Log) and the SSE stream."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from cairn.api import activity as activity_api


@pytest.fixture
def setup(make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    add_member(p, vic, "viewer")
    return {"ana": ana, "vic": vic, "out": out, "p": p, "pub": pub}


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def test_timeline_groups_and_filters(client, anon_client, login, setup, make_agent_token):
    login(client, setup["ana"])
    old = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    client.post(
        "/api/projects/priv/steps",
        json={
            "title": "Download data",
            "stage": "data",
            "started_at": _iso(old),
            "ended_at": _iso(old + timedelta(hours=1)),
        },
    )
    client.post("/api/projects/priv/runs", json={"name": "baseline"})
    h = make_agent_token(setup["ana"])
    anon_client.post(
        "/api/projects/priv/steps", headers=h, json={"title": "Agent eval", "stage": "eval"}
    )

    tl = client.get("/api/projects/priv/timeline").json()
    days = [d["date"] for d in tl["days"]]
    assert days[-1] == "2026-01-05" and days == sorted(days, reverse=True)
    items = [i for d in tl["days"] for i in d["items"]]
    kinds = [i["kind"] for i in items]
    # steps are step cards, not "step.logged" events
    assert kinds.count("step") == 2 and "step.logged" not in kinds
    assert "run.registered" in kinds and "project.created" in kinds
    step_card = next(
        i for i in items if i["kind"] == "step" and i["step"]["title"] == "Download data"
    )
    assert step_card["step"]["duration_s"] == 3600 and step_card["entity"]["url"].endswith(
        step_card["step"]["id"]
    )

    # filters
    def k(**params):
        tl = client.get("/api/projects/priv/timeline", params=params).json()
        return [i["summary"] for d in tl["days"] for i in d["items"]]

    assert k(stage="data") == ["Download data"]
    assert k(actor_kind="agent") == ["Agent eval"]
    assert k(actor=h.agent_id) == ["Agent eval"]
    assert k(kind="run.") == ['Registered run "baseline"']
    assert set(k(kind="step")) == {"Download data", "Agent eval"}
    assert k(q="baseline") == ['Registered run "baseline"']
    assert k(since="2026-01-01", until="2026-02-01") == ["Download data"]
    # only steps that did not work: step cards with these statuses, no events
    client.post(
        "/api/projects/priv/steps",
        json={"title": "Try bigger batch", "stage": "train", "status": "failed"},
    )
    client.post(
        "/api/projects/priv/steps",
        json={"title": "Drop old sensor", "stage": "data", "status": "abandoned"},
    )
    assert set(k(step_status="failed,abandoned")) == {"Try bigger batch", "Drop old sensor"}
    assert k(step_status="failed,abandoned", stage="data") == ["Drop old sensor"]
    assert set(k(step_status="done")) == {"Download data", "Agent eval"}
    bad = client.get("/api/projects/priv/timeline", params={"step_status": "broken"})
    assert bad.status_code == 422
    # paging with before
    first = client.get("/api/projects/priv/timeline", params={"limit": 2}).json()
    assert first["count"] == 2 and first["next_before"]
    rest = client.get(
        "/api/projects/priv/timeline", params={"limit": 50, "before": first["next_before"]}
    ).json()
    assert rest["count"] >= 2 and rest["next_before"] is None


def test_stages_and_live_activity_routes_are_gone(client, login, setup):
    """Log › Stages and Log › Live were removed; the timeline and the stream stay."""
    login(client, setup["ana"])
    assert client.get("/api/projects/priv/timeline/stages").status_code == 404
    assert client.get("/api/projects/priv/activity").status_code == 404
    assert client.get("/api/projects/priv/timeline").status_code == 200


def test_permissions(new_client, anon_client, login, setup, client):
    for path in ("timeline", "activity/stream?max_s=0.5"):
        assert anon_client.get(f"/api/projects/priv/{path}").status_code == 404
        oc = login(new_client(), setup["out"])
        assert oc.get(f"/api/projects/priv/{path}").status_code == 404
    vc = login(new_client(), setup["vic"])
    assert vc.get("/api/projects/priv/timeline").status_code == 200
    # public project readable anonymously
    login(client, setup["ana"])
    client.post("/api/projects/pub/steps", json={"title": "Public step"})
    tl = anon_client.get("/api/projects/pub/timeline").json()
    assert any(i["summary"] == "Public step" for d in tl["days"] for i in d["items"])


def _read_sse(client, url, **kw):
    messages, cur = [], {}
    with client.stream("GET", url, **kw) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line == "":
                if "data" in cur:  # skip the "retry:" message
                    messages.append(cur)
                cur = {}
                continue
            if line.startswith(":"):
                continue
            field, _, value = line.partition(": ")
            cur[field] = value
    return messages


def test_activity_stream(client, login, setup, monkeypatch, anon_client):
    monkeypatch.setattr(activity_api, "POLL_SECONDS", 0.05)
    login(client, setup["ana"])
    client.post("/api/projects/priv/steps", json={"title": "s1"})
    client.post("/api/projects/priv/steps", json={"title": "s2"})
    msgs = _read_sse(
        client, "/api/projects/priv/activity/stream", params={"after_seq": 1, "max_s": 0.6}
    )
    kinds = [m.get("event") for m in msgs]
    assert kinds[0] == "hello" and kinds[-1] == "bye"
    events = [json.loads(m["data"]) for m in msgs if m.get("event") == "event"]
    assert [e["event"]["kind"] for e in events] == ["step.logged", "step.logged"]
    assert events[0]["entity"]["title"] == "s1"
    assert [m["id"] for m in msgs if m.get("event") == "event"] == ["2", "3"]
    # Last-Event-ID resumes after that seq
    msgs = _read_sse(
        client,
        "/api/projects/priv/activity/stream",
        params={"max_s": 0.5},
        headers={"Last-Event-ID": "2"},
    )
    assert [
        json.loads(m["data"])["entity"]["title"] for m in msgs if m.get("event") == "event"
    ] == ["s2"]
    # a browser reconnect sends both: the later one wins
    msgs = _read_sse(
        client,
        "/api/projects/priv/activity/stream",
        params={"after_seq": 1, "max_s": 0.5},
        headers={"Last-Event-ID": "2"},
    )
    assert len([m for m in msgs if m.get("event") == "event"]) == 1
    # default: only new events (none here)
    msgs = _read_sse(client, "/api/projects/priv/activity/stream", params={"max_s": 0.5})
    assert [m.get("event") for m in msgs] == ["hello", "bye"]
    # public project: anonymous can stream
    client.post("/api/projects/pub/steps", json={"title": "open"})
    msgs = _read_sse(
        anon_client, "/api/projects/pub/activity/stream", params={"after_seq": 0, "max_s": 0.5}
    )
    assert any(m.get("event") == "event" for m in msgs)


def test_stream_stops_when_access_is_lost(client, login, setup, monkeypatch, db, new_client):
    from cairn.models import Membership

    monkeypatch.setattr(activity_api, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(activity_api, "RECHECK_SECONDS", 0.0)
    vc = login(new_client(), setup["vic"])
    m = db.query(Membership).filter_by(user_id=setup["vic"].id).one()
    db.delete(m)
    db.commit()
    # the dependency check already fails now
    assert vc.get("/api/projects/priv/activity/stream?max_s=0.5").status_code == 404
    assert activity_api._still_allowed(setup["p"].id, setup["vic"].id, None) is False
    assert activity_api._still_allowed(setup["p"].id, setup["ana"].id, None) is True
    assert activity_api._still_allowed(setup["pub"].id, None, None) is True
