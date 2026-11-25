"""0.2.0 review fixes (fixer 1): search filters for people who left, the id filter in chunks,
empty and negated filters in the CLI, and the short (hook) briefing primer."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cairn import cli, search
from cairn.api.agent_loop import SHORT_MAX_LINES, briefing_text
from cairn.db import utcnow
from cairn.models.tasks import Task


def _api(client, method, path, json=None, headers=None):
    r = client.request(method, path, json=json, headers=headers or {})
    assert r.status_code < 400, r.text
    return r.json() if r.content else None


def _ids(client, q, slug="snow"):
    r = client.get(f"/api/projects/{slug}/search", params={"q": q, "limit": 100})
    assert r.status_code == 200, (q, r.text)
    return {h["id"] for h in r.json()["items"]}


# --------------------------------------------------------------------------- people who left


@pytest.fixture
def left(client, make_user, make_project, add_member, login, make_agent_token):
    """Lena (and her agent lena-codex) made a result, a dataset and a run; then Ann removed her
    with "Hand over and remove" to Tom."""
    ann = make_user("ann@example.org", "Ann Owner")
    tom = make_user("tom@example.org", "Tom Berg")
    lena = make_user("lena@example.org", "Lena Kurz")
    p = make_project(ann, slug="snow")
    add_member(p, tom, "editor")
    add_member(p, lena, "editor")
    lena_tok = make_agent_token(lena, agent_name="lena-codex", kind="codex")
    P = "/api/projects/snow"
    out = {"ann": ann, "tom": tom, "lena": lena, "p": p}
    out["f"] = _api(client, "POST", f"{P}/findings", {"title": "Snow cover drops"}, lena_tok)
    out["d"] = _api(client, "POST", f"{P}/datasets", {"name": "Snow daily"}, lena_tok)
    out["r"] = _api(client, "POST", f"{P}/runs", {"name": "snow-run", "status": "done"}, lena_tok)
    login(client, ann)
    r = client.delete(f"{P}/members/{lena.id}", params={"handover_to": tom.email})
    assert r.status_code == 204, r.text
    return out


def test_by_and_agent_find_the_work_of_a_removed_member(client, left):
    L = left
    work = {L["f"]["id"], L["d"]["id"], L["r"]["id"]}
    assert work <= _ids(client, "by:lena")
    assert work <= _ids(client, "by:lena@example.org")
    assert work <= _ids(client, 'by:"Lena Kurz"')
    assert _ids(client, "agent:lena-codex") == work
    assert _ids(client, "agent:codex") == work  # the kind too
    assert _ids(client, "by:lena type:result") == {L["f"]["id"]}
    # a name no one here ever had is still an error
    r = client.get("/api/projects/snow/search", params={"q": "by:nobody"})
    assert r.status_code == 400 and "No one here matches by:nobody" in r.json()["detail"]
    # members still win: by:tom is Tom (no change)
    assert L["f"]["id"] not in _ids(client, "by:tom")


def test_removed_member_through_mcp_search(client, left, make_agent_token):
    from test_mcp import call

    bot = make_agent_token(left["ann"])
    out = call(client, bot, "search", query="by:lena type:data", project="snow")
    assert [i["id"] for i in out["items"]] == [left["d"]["id"]]


# --------------------------------------------------------------------------- many text hits


def test_filtered_search_keeps_text_hits_past_the_row_cap(
    client, make_user, make_project, login, db, monkeypatch
):
    """More than ID_CHUNK ids of one type match the words: the ids go into the SQL in chunks, so
    the row cap (FILTERED_MAX) never drops a late match and `total` is right."""
    from cairn.search import index_entity

    ann = make_user("ann@example.org", "Ann Owner")
    p = make_project(ann, slug="snow")
    login(client, ann)
    now = utcnow()
    tasks = [
        Task(
            project_id=p.id,
            number=10 + i,
            title=f"Chore {i} loss" if i >= 400 else f"Chore {i}",
            status="todo",
            created_by_user_id=ann.id,
            created_at=now - timedelta(minutes=i),
        )
        for i in range(1400)
    ]
    db.add_all(tasks)
    db.flush()
    for t in tasks:
        index_entity(db, p.id, "task", t.id, t.title, "")
    db.commit()
    monkeypatch.setattr(search, "FILTERED_MAX", 300)  # the cap, small: the first rows don't match
    r = client.get("/api/projects/snow/search", params={"q": "loss is:open type:task", "limit": 5})
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 1000
    hits, total = search.search(db, p.id, "loss is:open type:task", limit=2000, user_id=ann.id)
    assert total == 1000 and len({h.entity_id for h in hits}) == 1000


# --------------------------------------------------------------------------- empty filters


@pytest.mark.parametrize(
    ("q", "says"),
    [("agent:", '"agent:" needs a value'), ("by:", '"by:" needs a value'), ("type:", "type:run")],
)
def test_an_empty_filter_alone_is_an_error(q, says):
    with pytest.raises(search.SearchQueryError) as e:
        search.search(None, "p", q)  # type: ignore[arg-type]  # raises before the database
    assert says in str(e.value)


def test_an_empty_filter_next_to_words_is_still_ignored(client, left):
    assert left["f"]["id"] in _ids(client, "cover agent:")
    r = client.get("/api/projects/snow/search", params={"q": "agent:"})
    assert r.status_code == 400 and '"agent:" needs a value' in r.json()["detail"]


# --------------------------------------------------------------------------- CLI


def test_cli_negated_filter_and_empty_filter_get_the_clear_message(
    app, left, make_agent_token, tmp_path, monkeypatch
):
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
    tok = make_agent_token(left["ann"])
    res = runner.invoke(
        cli.app, ["login", "--url", "http://testserver", "--token", tok.token, "--project", "snow"]
    )
    assert res.exit_code == 0, res.output
    res = runner.invoke(cli.app, ["search", "-is:open", "type:task"])
    assert res.exit_code != 0
    assert "a filter cannot be negated" in res.output, res.output
    assert "No such option" not in res.output
    # options still work around such a word
    res = runner.invoke(cli.app, ["search", "--json", "-is:open", "--project", "snow"])
    assert "a filter cannot be negated" in res.output, res.output
    res = runner.invoke(cli.app, ["search", "agent:"])
    assert res.exit_code != 0 and '"agent:" needs a value' in res.output, res.output
    # by: for a person who left, from the CLI
    res = runner.invoke(cli.app, ["search", "by:lena", "type:result"])
    assert res.exit_code == 0, res.output
    assert f"result:{left['f']['id']}" in res.output
    for c in clients:
        c.close()


# --------------------------------------------------------------------------- short briefing


PRIMER = [
    "Start here: Map snow cover from satellites.",
    "Key decisions:",
    "  - D1 Use MODIS: daily and free",
    "  - D2 Mask clouds first",
    "Datasets in use:",
    "  - Snow daily",
    "Open issues (1):",
    "  - issue:1 [high] Gaps in 2003",
]


def _brief(primer, **extra):
    out = {
        "project": {"name": "Snow", "slug": "snow"},
        "you": "codex (for Ann)",
        "access": "read, write",
        "primer": {"lines": primer},
        **extra,
    }
    return briefing_text(out, short=True).splitlines()


def test_short_briefing_keeps_the_primer_on_lines():
    lines = _brief(PRIMER)
    assert "New here? The project in short:" in lines
    assert "  Key decisions: D1 Use MODIS: daily and free; D2 Mask clouds first" in lines
    assert "  Datasets in use: Snow daily" in lines
    assert "  Open issues (1): issue:1 [high] Gaps in 2003" in lines
    assert "  Start here: Map snow cover from satellites." in lines
    assert len(lines) <= SHORT_MAX_LINES


def test_short_briefing_primer_fits_the_cap_when_space_is_short():
    busy = {
        "safety": "Be careful",
        "warning": "Old token",
        "session_key": "s-1",
        "your_running_steps": [{"ref": "step:1", "title": "x"}],
        "your_tasks": [{"ref": "task:1", "title": "y"}],
        "waiting_for_your_person": 2,
        "open_issues": [{"ref": "issue:1", "title": "z"}],
        "runs_failed_or_lost": [{"ref": "run:1", "title": "r"}],
        "waiting_for_you": [{"ref": "idea:1", "title": "i"}],
        "rules_for_agents": "Log every step.",
        "tools": "Tools: log_step, search",
    }
    lines = _brief(PRIMER, **busy)
    assert len(lines) <= SHORT_MAX_LINES
    text = "\n".join(lines)
    # nothing of the primer is lost, and the lines after it stay (rules, tools, how to end)
    for part in ("Start here:", "Key decisions:", "Datasets in use:", "Open issues (1):"):
        assert part in text
    assert lines[-1].startswith("Log as you go")
    assert any(x.startswith("Rules for agents:") for x in lines)
