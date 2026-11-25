"""0.2.0 (plan section 5, item 5): one bell item per run group.

Failed (or lost) runs of the same group fold into ONE notification that updates ("3 failed: OOM 2,
killed 1"), and "sweep finished: ..." when no run of the group is running any more. Runs without
a group behave as before. Done / Snooze work on the folded item."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from cairn.db import utcnow
from cairn.models.core import Notification
from cairn.notify import reason_label


def _api(client, method, path, json=None, headers=None, status=None):
    r = client.request(method, path, json=json, headers=headers or {})
    if status is not None:
        assert r.status_code == status, r.text
    else:
        assert r.status_code < 400, r.text
    return r.json() if r.content else None


@pytest.fixture
def team(client, make_user, make_project, add_member, login, make_agent_token):
    ana = make_user("ana@example.org", "Ana Arts")
    tom = make_user("tom@example.org", "Tom Berg")
    p = make_project(ana, slug="river")
    add_member(p, tom, "editor")
    login(client, ana)
    bot = make_agent_token(ana, scopes=("read", "write"))
    return {"ana": ana, "tom": tom, "p": p, "bot": bot, "slug": p.slug}


def P(slug, path=""):
    return f"/api/projects/{slug}{path}"


def _run(client, slug, name, group="", headers=None):
    body = {"name": name, "status": "running"}
    if group:
        body["group"] = group
    return _api(client, "POST", P(slug, "/runs"), body, headers)


def _end(client, slug, run, status, reason="", headers=None):
    body = {"status": status}
    if reason:
        body["end_reason"] = reason
    return _api(client, "PATCH", P(slug, f"/runs/{run['id']}"), body, headers)


def _run_items(client, view="needs"):
    items = _api(client, "GET", f"/api/notifications?view={view}")["items"]
    return [n for n in items if n["reason"] == "run"]


def test_reason_labels():
    assert reason_label("CUDA out of memory at batch 64") == "OOM"
    assert reason_label("OOM killer") == "OOM"
    assert reason_label("killed (time limit or preempted)") == "killed"
    assert reason_label("killed after SIGUSR1 (a warning signal, e.g. sbatch --signal)") == "killed"
    assert reason_label("stopped by SIGINT (Ctrl-C)") == "stopped"
    assert reason_label("exit code 1") == "exit 1"
    assert reason_label("exit code 137") == "killed"
    assert reason_label("") == "no reason given"
    assert reason_label("Zoom call ended") == "zoom call ended"  # "zoom" is not OOM


def test_group_failures_fold_into_one_item_then_sweep_finished(client, team, db):
    slug, bot = team["slug"], team["bot"]
    runs = [_run(client, slug, f"lr-{i}", "lr-sweep", bot) for i in range(5)]
    _end(client, slug, runs[0], "failed", "CUDA out of memory", bot)
    _end(client, slug, runs[1], "failed", "out of memory", bot)
    _end(client, slug, runs[2], "failed", "killed (time limit or preempted)", bot)
    items = _run_items(client)
    assert len(items) == 1, items
    g = items[0]["group"]
    assert g["name"] == "lr-sweep"
    assert g["text"] == "3 failed: OOM 2, killed 1; 2 still running"
    assert g["finished"] is False and g["failed"] == 3 and g["running"] == 2
    assert g["reasons"] == [{"reason": "OOM", "count": 2}, {"reason": "killed", "count": 1}]
    assert items[0]["url"] == f"/p/{slug}/runs?group=lr-sweep"
    assert items[0]["title"] == "Runs in lr-sweep"
    # the event is the newest failure
    assert runs[2]["id"] == items[0]["event"]["entity_id"]
    assert _api(client, "GET", "/api/notifications/unread_count")["count"] == 1

    # read it, then one more run ends well: nothing new while one still runs
    _api(client, "POST", f"/api/notifications/{items[0]['id']}/read")
    _end(client, slug, runs[3], "done", headers=bot)
    again = _run_items(client)
    assert len(again) == 1 and again[0]["read_at"] is not None
    assert again[0]["group"]["text"] == "3 failed: OOM 2, killed 1; 1 still running"

    # the last run ends: "sweep finished", unread again, still ONE item (same row)
    _end(client, slug, runs[4], "done", headers=bot)
    last = _run_items(client)
    assert len(last) == 1 and last[0]["id"] == items[0]["id"]
    assert last[0]["read_at"] is None
    assert last[0]["group"]["text"] == "sweep finished: 2 done, 3 failed (OOM 2, killed 1)"
    assert last[0]["group"]["finished"] is True
    rows = db.scalars(select(Notification).where(Notification.reason == "run")).all()
    assert len(rows) == 1


def test_runs_without_a_group_behave_as_before(client, team):
    slug = team["slug"]
    a = _run(client, slug, "solo-a")
    b = _run(client, slug, "solo-b")
    _end(client, slug, a, "failed", "exit code 1")
    _end(client, slug, b, "failed", "exit code 2")
    items = _run_items(client)
    assert sorted(n["title"] for n in items) == ["solo-a", "solo-b"]
    assert all(n["group"] is None for n in items)
    # a done run without a group never notifies
    c = _run(client, slug, "solo-c")
    _end(client, slug, c, "done")
    assert len(_run_items(client)) == 2


def test_group_of_one_run_shows_as_a_single_run(client, team):
    slug = team["slug"]
    a = _run(client, slug, "only-one", "tiny")
    _end(client, slug, a, "failed", "exit code 1")
    items = _run_items(client)
    assert len(items) == 1 and items[0]["group"] is None and items[0]["title"] == "only-one"


def test_sweep_that_all_went_well_gives_one_finished_item(client, team):
    slug, bot = team["slug"], team["bot"]
    runs = [_run(client, slug, f"seed-{i}", "seeds", bot) for i in range(3)]
    _end(client, slug, runs[0], "done", headers=bot)
    _end(client, slug, runs[1], "done", headers=bot)
    assert _run_items(client) == []
    _end(client, slug, runs[2], "done", headers=bot)
    items = _run_items(client)
    assert len(items) == 1
    assert items[0]["group"]["text"] == "sweep finished: 3 done"
    # editing a done run later does not ring again
    _api(client, "PATCH", P(slug, f"/runs/{runs[2]['id']}"), {"intent": "seed check"}, bot)
    _api(client, "POST", f"/api/notifications/{items[0]['id']}/read")
    assert _run_items(client)[0]["read_at"] is not None


def test_done_and_snooze_work_on_the_folded_item(client, team):
    slug, bot = team["slug"], team["bot"]
    runs = [_run(client, slug, f"g-{i}", "grid", bot) for i in range(4)]
    _end(client, slug, runs[0], "failed", "exit code 1", bot)
    item = _run_items(client)[0]
    _api(client, "POST", f"/api/notifications/{item['id']}/done", {"done": True})
    assert _run_items(client) == []
    assert [n["id"] for n in _run_items(client, "done")] == [item["id"]]
    # a new failure of the group brings the same item back (new facts), unread
    _end(client, slug, runs[1], "failed", "exit code 1", bot)
    back = _run_items(client)
    assert [n["id"] for n in back] == [item["id"]]
    assert back[0]["done_at"] is None and back[0]["read_at"] is None
    assert back[0]["group"]["text"] == "2 failed: exit 1; 2 still running"
    # snoozed: a new failure updates the text but the snooze stays
    _api(client, "POST", f"/api/notifications/{item['id']}/snooze", {"preset": "tomorrow"})
    _end(client, slug, runs[2], "failed", "out of memory", bot)
    assert _run_items(client) == []
    snoozed = _run_items(client, "snoozed")
    assert [n["id"] for n in snoozed] == [item["id"]]
    assert snoozed[0]["snooze_until"] is not None
    assert snoozed[0]["group"]["failed"] == 3


def test_old_item_is_not_reused_after_the_window(client, team, db):
    slug, bot = team["slug"], team["bot"]
    runs = [_run(client, slug, f"w-{i}", "weekly", bot) for i in range(3)]
    _end(client, slug, runs[0], "failed", "exit code 1", bot)
    n = db.scalar(select(Notification).where(Notification.reason == "run"))
    n.created_at = utcnow() - timedelta(days=2)
    db.commit()
    _end(client, slug, runs[1], "failed", "exit code 1", bot)
    assert len(_run_items(client)) == 2


def test_folds_per_person_and_per_group(client, team, new_client, login):
    slug, bot = team["slug"], team["bot"]
    tom_client = login(new_client(), team["tom"])
    a = [_run(client, slug, f"a-{i}", "alpha", bot) for i in range(2)]
    b = [_run(client, slug, f"b-{i}", "beta", bot) for i in range(2)]
    t = [_run(tom_client, slug, f"t-{i}", "alpha") for i in range(2)]
    _end(client, slug, a[0], "failed", "exit code 1", bot)
    _end(client, slug, b[0], "failed", "exit code 1", bot)
    _end(tom_client, slug, t[0], "failed", "exit code 1")
    _end(client, slug, a[1], "failed", "exit code 1", bot)
    ana_items = _run_items(client)
    assert sorted(n["group"]["name"] for n in ana_items) == ["alpha", "beta"]
    tom_items = _run_items(tom_client)
    assert [n["group"]["name"] for n in tom_items] == ["alpha"]
    # counts are for the whole group (as on its runs page): Ana's 2 + Tom's 1 failed
    alpha = next(n for n in ana_items if n["group"]["name"] == "alpha")
    assert alpha["group"]["failed"] == 3 and alpha["group"]["running"] == 1
    assert _api(client, "GET", "/api/notifications/counts")["needs"] == 2


def test_lost_runs_are_counted_and_do_not_block_finished(client, team, db):
    from cairn.models.log import Run

    slug = team["slug"]
    runs = [_run(client, slug, f"l-{i}", "lostgrp") for i in range(3)]
    old = utcnow() - timedelta(days=5)
    row = db.get(Run, runs[0]["id"])
    row.created_at = row.updated_at = row.started_at = old
    db.commit()
    db.execute(Run.__table__.update().where(Run.id == row.id).values(updated_at=old))
    db.commit()
    _end(client, slug, runs[1], "failed", "exit code 3")
    item = _run_items(client)[0]
    assert item["group"]["lost"] == 1
    assert item["group"]["text"] == "1 failed: exit 3; 1 lost; 1 still running"
    _end(client, slug, runs[2], "done")
    item = _run_items(client)[0]
    assert item["group"]["text"] == "sweep finished: 1 done, 1 failed (exit 3), 1 lost"


def test_reason_counts_text(client, team):
    slug = team["slug"]
    runs = [_run(client, slug, f"c-{i}", "codes") for i in range(5)]
    whys = ["exit code 1", "exit code 1", "out of memory", "Segfault", ""]
    for run, why in zip(runs, whys, strict=True):
        _end(client, slug, run, "failed", why)
    g = _run_items(client)[0]["group"]
    assert g["text"] == ("sweep finished: 5 failed (exit 1 ×2, OOM 1, no reason given 1, other 1)")
