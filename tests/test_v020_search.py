"""0.2.0 (plan section 5, item 7): search filters.

type: by: agent: is:negative|checked|needs-check|unchecked|open|mine|lost since: until: on:,
combined with free words, through one parser (cairn.search.parse_query) for the web box
(GET /search), the MCP tool `search` and `cairn search`."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from cairn import search
from cairn.db import utcnow
from cairn.models.log import Finding, Run
from cairn.models.tasks import Task

# --------------------------------------------------------------------------- parser


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("snow mask", {"text": "snow mask"}),
        ("type:run snow", {"text": "snow", "types": ["run"]}),
        ("type:results,questions", {"types": ["finding", "thread"]}),
        ("type:data type:run", {"types": ["dataset", "run"]}),
        ("by:me by:Ana", {"by": ["me", "ana"]}),
        ('by:"Ana Arts" mask', {"by": ["ana arts"], "text": "mask"}),
        ("agent:Claude-Code", {"agents": ["claude-code"]}),
        ("is:open is:mine", {"is_": ["open", "mine"]}),
        ("is:needs_check", {"is_": ["needs-check"]}),
        ("IS:Lost", {"is_": ["lost"]}),
        ("run:abc http://x.org 12:30", {"text": "run:abc http://x.org 12:30"}),
        ("author:ana", {"by": ["ana"]}),
        ("type: snow", {"text": "snow"}),  # a filter still being typed is ignored
    ],
)
def test_parse(q, want):
    sq = search.parse_query(q)
    for k, v in want.items():
        assert getattr(sq, k) == v, (q, k, getattr(sq, k))
    for k in {"text", "types", "by", "agents", "is_"} - set(want):
        assert not getattr(sq, k), (q, k)


def test_parse_dates():
    sq = search.parse_query("on:2026-11-20")
    assert sq.since == datetime(2026, 11, 20, tzinfo=UTC)
    assert sq.until == datetime(2026, 11, 21, tzinfo=UTC)
    sq = search.parse_query("since:2026-11-01 until:2026-11-20")
    assert sq.since == datetime(2026, 11, 1, tzinfo=UTC)
    assert sq.until == datetime(2026, 11, 21, tzinfo=UTC)  # until a day = that whole day
    sq = search.parse_query("since:7d")
    assert abs((datetime.now(UTC) - sq.since) - timedelta(days=7)) < timedelta(seconds=5)


@pytest.mark.parametrize(
    ("q", "says"),
    [
        ("type:banana", "type:banana is unknown"),
        ("is:great", "is:great is unknown"),
        ("since:yesterday", "since:yesterday is not a date"),
        ("on:2026-13-01", "on:2026-13-01 is not a date"),
        ("on:7d", "on:7d is not a date"),
        ("tpye:run", 'Unknown filter "tpye:". Did you mean type:?'),
        ("status:open", "use is:open"),
        ("-type:run", "cannot be negated"),
        ("since:2026-11-20 until:2026-11-01", "since: must be before until:"),
        ("is:checked is:needs-check", "cannot both be true"),
    ],
)
def test_parse_errors(q, says):
    with pytest.raises(search.SearchQueryError) as e:
        search.parse_query(q)
    assert says in str(e.value)
    assert "Example: " in str(e.value)


# --------------------------------------------------------------------------- REST


def _api(client, method, path, json=None, headers=None, status=None):
    r = client.request(method, path, json=json, headers=headers or {})
    if status is not None:
        assert r.status_code == status, r.text
    else:
        assert r.status_code < 400, r.text
    return r.json() if r.content else None


@pytest.fixture
def lab(client, make_user, make_project, add_member, login, make_agent_token, new_client, db):
    """Ana (logged in on `client`), Tom (editor, own client), Ana's agent claude-code."""
    ana = make_user("ana@example.org", "Ana Arts")
    tom = make_user("tom@example.org", "Tom Berg")
    p = make_project(ana, slug="lab")
    add_member(p, tom, "editor")
    login(client, ana)
    tom_c = login(new_client(), tom)
    bot = make_agent_token(ana, scopes=("read", "write"))
    P = "/api/projects/lab"
    out = {"ana": ana, "tom": tom, "p": p, "bot": bot, "tom_c": tom_c, "P": P}
    # tasks: one open by Ana, one done by Ana, one by Tom assigned to Ana
    out["t_open"] = _api(client, "POST", f"{P}/tasks", {"title": "Clean snow masks"})
    out["t_done"] = _api(
        client, "POST", f"{P}/tasks", {"title": "Old snow chore", "status": "done"}
    )
    out["t_for_ana"] = _api(
        tom_c, "POST", f"{P}/tasks", {"title": "Check river gauge", "assignee_user_id": ana.id}
    )
    # results: a negative one by the agent, a positive one by Tom (checked later)
    out["f_neg"] = _api(
        client,
        "POST",
        f"{P}/findings",
        {"title": "Snow mask did not help", "outcome": "negative"},
        bot,
    )
    out["f_pos"] = _api(tom_c, "POST", f"{P}/findings", {"title": "Snow model beats baseline"})
    out["f_old"] = _api(tom_c, "POST", f"{P}/findings", {"title": "River result checked"})
    # runs by the agent: one running (made lost below), one failed, one running
    out["r_lost"] = _api(
        client, "POST", f"{P}/runs", {"name": "snow-lost", "status": "running"}, bot
    )
    out["r_fail"] = _api(
        client, "POST", f"{P}/runs", {"name": "snow-fail", "status": "failed"}, bot
    )
    out["r_live"] = _api(
        client, "POST", f"{P}/runs", {"name": "river-live", "status": "running"}, bot
    )
    old = utcnow() - timedelta(days=5)
    db.execute(
        update(Run)
        .where(Run.id == out["r_lost"]["id"])
        .values(created_at=old, updated_at=old, started_at=old)
    )
    # checked result (not pinned: the check holds) and one whose check is stale
    now = utcnow()
    db.execute(
        update(Finding)
        .where(Finding.id == out["f_pos"]["id"])
        .values(status="checked", checked_at=now, checked_by_user_id=ana.id)
    )
    db.execute(
        update(Finding)
        .where(Finding.id == out["f_old"]["id"])
        .values(status="checked", checked_at=now, checked_by_user_id=ana.id, checked_sha="x" * 64)
    )
    # the done task is from last month
    db.execute(
        update(Task)
        .where(Task.id == out["t_done"]["id"])
        .values(created_at=datetime(2026, 10, 15, 12, tzinfo=UTC))
    )
    db.commit()
    return out


def _ids(client, q, path="/api/projects/lab/search", **params):
    r = client.get(path, params={"q": q, "limit": 100, **params})
    assert r.status_code == 200, r.text
    return {h["id"] for h in r.json()["items"]}


def test_filters_through_rest(client, lab):
    L = lab
    assert _ids(client, "snow type:task") == {L["t_open"]["id"], L["t_done"]["id"]}
    assert _ids(client, "snow type:task is:open") == {L["t_open"]["id"]}
    # filters alone list the items
    assert _ids(client, "is:open type:task") == {L["t_open"]["id"], L["t_for_ana"]["id"]}
    # is:mine = made by me (also by my agents) or assigned to me
    mine = _ids(client, "is:mine")
    assert L["t_for_ana"]["id"] in mine and L["f_neg"]["id"] in mine
    assert L["f_pos"]["id"] not in mine
    assert _ids(lab["tom_c"], "is:mine type:result") == {L["f_pos"]["id"], L["f_old"]["id"]}
    # by: a person (with their agents), agent: an agent
    assert _ids(client, "by:tom") == {L["t_for_ana"]["id"], L["f_pos"]["id"], L["f_old"]["id"]}
    assert _ids(client, "by:tom@example.org type:task") == {L["t_for_ana"]["id"]}
    assert _ids(client, "agent:claude-code snow") == {
        L["f_neg"]["id"],
        L["r_lost"]["id"],
        L["r_fail"]["id"],
    }
    assert _ids(client, "agent:any type:result") == {L["f_neg"]["id"]}
    # result states
    assert _ids(client, "is:negative") == {L["f_neg"]["id"]}
    assert _ids(client, "is:checked") == {L["f_pos"]["id"]}
    assert _ids(client, "is:needs-check") == {L["f_old"]["id"]}
    assert _ids(client, "is:unchecked type:result") == {L["f_neg"]["id"]}
    # lost runs
    assert _ids(client, "is:lost") == {L["r_lost"]["id"]}
    assert _ids(client, "type:run is:open") == {L["r_lost"]["id"], L["r_live"]["id"]}
    # dates
    assert _ids(client, "type:task on:2026-10-15") == {L["t_done"]["id"]}
    assert L["t_done"]["id"] not in _ids(client, "type:task since:2026-11-01")
    assert _ids(client, "type:task until:2026-10-31") == {L["t_done"]["id"]}
    # the type chips and type: both apply
    assert _ids(client, "snow is:open", types="task,run") == {L["t_open"]["id"], L["r_lost"]["id"]}
    assert _ids(client, "type:task", types="run") == set()
    # all projects (/api/search) too
    assert _ids(client, "is:negative", path="/api/search") == {L["f_neg"]["id"]}


def test_hits_are_newest_first_without_words_and_paged(client, lab):
    r = client.get("/api/projects/lab/search", params={"q": "type:task", "limit": 2})
    body = r.json()
    assert body["total"] == 3 and len(body["items"]) == 2
    assert body["items"][0]["id"] == lab["t_for_ana"]["id"]  # newest
    r2 = client.get("/api/projects/lab/search", params={"q": "type:task", "limit": 2, "offset": 2})
    assert [h["id"] for h in r2.json()["items"]] == [lab["t_done"]["id"]]
    # a hit with words keeps its snippet and title
    hit = client.get("/api/projects/lab/search", params={"q": "snow is:negative"}).json()
    assert hit["items"][0]["title"] == "Snow mask did not help"


def test_bad_filters_are_400_with_the_reason(client, lab):
    for q, says in [
        ("type:banana", "type:banana is unknown"),
        ("by:nobody", "No one here matches by:nobody"),
        ("agent:robot", "No agent here matches agent:robot"),
        ("type:doc is:lost", "is:lost does not fit docs: it is only for runs."),
        ("is:open is:negative", "No kind of item can be is:open and is:negative together."),
    ]:
        r = client.get("/api/projects/lab/search", params={"q": q})
        assert r.status_code == 400, (q, r.text)
        assert says in r.json()["detail"], (q, r.json())


def test_plain_words_work_as_before(client, lab):
    ids = _ids(client, "snow")
    assert {lab["t_open"]["id"], lab["f_neg"]["id"]} <= ids
    assert _ids(client, "") == set()


def test_guest_sees_only_shared_items_with_filters(client, lab, make_user, new_client, login, db):
    from cairn.models.core import Membership

    guest = make_user("gil@example.org", "Gil Guest")
    db.add(Membership(project_id=lab["p"].id, user_id=guest.id, role="guest", scopes=["tasks"]))
    db.commit()
    g = login(new_client(), guest)
    ids = _ids(g, "is:open")
    assert ids and ids <= {lab["t_open"]["id"], lab["t_for_ana"]["id"]}


# --------------------------------------------------------------------------- MCP and CLI


def test_mcp_search_takes_filters(client, lab):
    from test_mcp import ToolFailed, call

    out = call(client, lab["bot"], "search", query="snow is:negative", project="lab")
    assert [i["id"] for i in out["items"]] == [lab["f_neg"]["id"]]
    out = call(client, lab["bot"], "search", query="is:mine type:task", project="lab")
    assert {i["id"] for i in out["items"]} == {lab["t_open"]["id"], lab["t_done"]["id"],
                                              lab["t_for_ana"]["id"]}  # fmt: skip
    # the types argument takes the words people use
    out = call(client, lab["bot"], "search", query="snow", project="lab", types=["result"])
    assert {i["type"] for i in out["items"]} == {"finding"}
    with pytest.raises(ToolFailed) as e:
        call(client, lab["bot"], "search", query="is:great", project="lab")
    assert "is:great is unknown" in str(e.value)


def test_cli_search_takes_filters(app, lab, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from typer.testing import CliRunner

    from cairn import cli

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "CAIRN_OFFLINE"):
        monkeypatch.delenv(var, raising=False)
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    runner = CliRunner()
    tok = lab["bot"].token
    res = runner.invoke(
        cli.app, ["login", "--url", "http://testserver", "--token", tok, "--project", "lab"]
    )
    assert res.exit_code == 0, res.output
    res = runner.invoke(cli.app, ["search", "snow", "is:negative"])
    assert res.exit_code == 0, res.output
    assert f"result:{lab['f_neg']['id']}" in res.output
    assert "Snow mask did not help" in res.output
    res = runner.invoke(cli.app, ["search", "is:lost", "--json"])
    assert res.exit_code == 0, res.output
    assert lab["r_lost"]["id"] in res.output
    res = runner.invoke(cli.app, ["search", "is:great"])
    assert res.exit_code != 0
    assert "is:great is unknown" in res.output and "400" not in res.output
    for c in clients:
        c.close()


# --------------------------------------------------------------------------- speed


def test_fast_on_a_few_thousand_items(client, lab, db):
    from cairn.models.core import Project
    from cairn.search import index_entity

    p = db.get(Project, lab["p"].id)
    now = utcnow()
    tasks = []
    for i in range(3000):
        t = Task(
            project_id=p.id,
            number=1000 + i,
            title=f"Sweep chore {i} snow" if i % 3 else f"Sweep chore {i}",
            status="todo" if i % 2 else "done",
            created_by_user_id=lab["ana"].id if i % 4 else lab["tom"].id,
            created_at=now - timedelta(minutes=i),
        )
        tasks.append(t)
    db.add_all(tasks)
    db.flush()
    for t in tasks:
        index_entity(db, p.id, "task", t.id, t.title, "")
    db.commit()
    for q in ("snow is:open by:ana", "is:open type:task", "snow since:7d is:mine", "sweep"):
        start = time.perf_counter()
        r = client.get("/api/projects/lab/search", params={"q": q, "limit": 20})
        took = time.perf_counter() - start
        assert r.status_code == 200, r.text
        assert r.json()["total"] > 0
        assert took < 1.5, (q, took)
