"""0.2.0 review fixes (fixer 3): grouped run alerts and e-mail, handover notifications, tokens
and follows after a rebuild, and the wording of token messages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from cairn.models.core import ApiToken, Event, Follow, Notification, Project
from cairn.models.docs import Doc
from cairn.notify import reason_label

P = "/api/projects"


def _api(client, method, path, json=None, headers=None, status=None):
    r = client.request(method, path, json=json, headers=headers or {})
    if status is not None:
        assert r.status_code == status, r.text
    else:
        assert r.status_code < 400, r.text
    return r.json() if r.content else None


def _token_id(db, raw: str) -> str:
    from cairn.auth import sha256_hex

    return db.scalar(select(ApiToken.id).where(ApiToken.token_hash == sha256_hex(raw)))


# --------------------------------------------------------------------------- run alerts


@pytest.fixture
def lab(client, make_user, make_project, add_member, login, make_agent_token):
    ana = make_user("ana@example.org", "Ana Arts")
    p = make_project(ana, slug="river")
    login(client, ana)
    bot = make_agent_token(ana, scopes=("read", "write"))
    return {"ana": ana, "p": p, "bot": bot, "slug": p.slug}


def _run(client, slug, name, group, headers):
    body = {"name": name, "status": "running", "group": group}
    return _api(client, "POST", f"{P}/{slug}/runs", body, headers)


def _end(client, slug, run, status, reason, headers):
    body = {"status": status, **({"end_reason": reason} if reason else {})}
    return _api(client, "PATCH", f"{P}/{slug}/runs/{run['id']}", body, headers)


def _run_items(client, view="needs"):
    items = _api(client, "GET", f"/api/notifications?view={view}")["items"]
    return [n for n in items if n["reason"] == "run"]


def test_reason_label_keeps_the_written_case():
    assert reason_label("ValueError: bad batch") == "ValueError: bad batch"
    assert reason_label("Zoom call ended") == "Zoom call ended"  # "zoom" is not OOM
    assert reason_label("  CUDA   Out Of Memory ") == "OOM"
    assert reason_label("Exit code 2") == "exit 2"
    long = "RuntimeError: " + "x" * 60
    assert reason_label(long) == long[:39] + "…"


def test_group_text_shows_the_error_as_written(client, lab):
    slug, bot = lab["slug"], lab["bot"]
    runs = [_run(client, slug, f"nb-{i}", "nbgroup", bot) for i in range(3)]
    _end(client, slug, runs[0], "done", "", bot)
    _end(client, slug, runs[1], "done", "", bot)
    _end(client, slug, runs[2], "failed", "ValueError: bad batch", bot)
    g = _run_items(client)[0]["group"]
    assert g["text"] == "sweep finished: 2 done, 1 failed (ValueError: bad batch)"


def test_sweep_finished_is_mailed_after_the_first_failure_was(client, lab, db):
    """The first failure of a group is mailed; later failures only fold (no mail per failure);
    when the group finishes, the same item is mailed again with "sweep finished"."""
    from cairn import mail

    slug, bot = lab["slug"], lab["bot"]
    _api(client, "PUT", "/api/notifications/email", {"mode": "now"})
    sent: list[tuple[str, str, str]] = []

    def fake(to, subject, text):
        sent.append((to, subject, text))

    def at_noon() -> datetime:
        return datetime.now(UTC).replace(hour=12, minute=0) + timedelta(days=1)

    runs = [_run(client, slug, f"s-{i}", "g", bot) for i in range(3)]
    _end(client, slug, runs[0], "failed", "exit code 1", bot)
    assert mail.send_due(now=at_noon(), send=fake) == 1
    assert "1 failed: exit 1; 2 still running" in sent[-1][2]
    _end(client, slug, runs[1], "failed", "exit code 1", bot)
    assert mail.send_due(now=at_noon(), send=fake) == 0  # folded, the sweep still runs
    _end(client, slug, runs[2], "done", "", bot)
    assert mail.send_due(now=at_noon(), send=fake) == 1
    assert "sweep finished: 1 done, 2 failed (exit 1)" in sent[-1][1]
    assert mail.send_due(now=at_noon(), send=fake) == 0  # never twice
    db.rollback()
    assert len(db.scalars(select(Notification).where(Notification.reason == "run")).all()) == 1


def test_a_saved_run_item_is_not_moved_to_another_run(client, lab):
    slug, bot = lab["slug"], lab["bot"]
    runs = [_run(client, slug, f"k-{i}", "keep", bot) for i in range(3)]
    _end(client, slug, runs[0], "failed", "out of memory", bot)
    item = _run_items(client)[0]
    _api(client, "POST", f"/api/notifications/{item['id']}/save", {"saved": True})
    _end(client, slug, runs[1], "failed", "exit code 1", bot)
    saved = _run_items(client, "saved")
    assert [n["id"] for n in saved] == [item["id"]]
    assert saved[0]["event"]["entity_id"] == runs[0]["id"]
    fresh = [n for n in _run_items(client) if n["id"] != item["id"]]
    assert len(fresh) == 1 and fresh[0]["event"]["entity_id"] == runs[1]["id"]


def test_mcp_update_of_a_failed_run_does_not_alert_again(client, lab, db):
    from cairn.mcp_server import run_tool

    bot, slug = lab["bot"], lab["slug"]

    def reg(name: str, **kw):
        return run_tool(
            "register_run", bot.token, project=slug, name=name, group="mg", intent="test", **kw
        )

    reg("m-0")
    reg("m-1")
    reg("m-2")
    reg("m-0", status="failed", end_reason="exit code 1")
    db.rollback()
    item = _run_items(client)[0]
    _api(client, "POST", f"/api/notifications/{item['id']}/done", {"done": True})
    reg("m-0", status="failed", metrics={"loss": 1.5})  # same status, new numbers
    assert _run_items(client) == []
    ev = db.scalars(
        select(Event).where(Event.kind == "run.updated").order_by(Event.seq.desc())
    ).first()
    assert ev.payload["from"] == "failed" and ev.payload["status"] == "failed"
    # a real change still alerts: another run of the group fails
    reg("m-1", status="failed", end_reason="exit code 1")
    assert [n["id"] for n in _run_items(client)] == [item["id"]]


# --------------------------------------------------------------------------- handover


@pytest.fixture
def team(client, db, make_user, make_project, add_member, make_user_token, make_agent_token):
    ann = make_user("ann@example.org", "Ann")
    lena = make_user("lena@example.org", "Lena")
    tom = make_user("tom@example.org", "Tom")
    vic = make_user("vic@example.org", "Vic")
    project = make_project(ann, slug="lab", name="Lab")
    other = make_project(ann, slug="other", name="Other")
    later = make_project(ann, slug="later", name="Later")
    add_member(project, lena, "editor")
    add_member(project, tom, "editor")
    add_member(project, vic, "editor")
    add_member(other, lena, "editor")
    h = {u.name.lower(): make_user_token(u) for u in (ann, lena, tom, vic)}
    h["lena_all"] = make_agent_token(lena)  # a token for all of Lena's projects

    def post(who: str, path: str, body: dict) -> dict:
        return _api(client, "POST", f"{P}/lab{path}", body, h[who], status=201)

    # Tom made the tasks (so he follows them), Vic follows the whole project
    tasks = [
        post("tom", "/tasks", {"title": f"T{i}", "assignee_user_id": lena.id}) for i in range(4)
    ]
    db.add(Follow(user_id=vic.id, project_id=project.id, target_type=None, target_id=None))
    db.commit()
    step = post("lena", "/steps/start", {"title": "Train", "why": "baseline"})
    ds = post("lena", "/datasets", {"name": "Snow daily"})
    res = post("lena", "/findings", {"title": "U-Net wins"})
    return {
        "client": client,
        "db": db,
        "h": h,
        "ann": ann,
        "lena": lena,
        "tom": tom,
        "vic": vic,
        "project": project,
        "other": other,
        "later": later,
        "tasks": tasks,
        "step": step,
        "ds": ds,
        "res": res,
        "add_member": add_member,
    }


def test_handover_sends_one_notification_not_one_per_item(team):
    c, h, db, tom, vic = team["client"], team["h"], team["db"], team["tom"], team["vic"]
    old = set(db.scalars(select(Notification.id)))
    r = c.post(
        f"{P}/lab/members/lena/handover", json={"to": "tom", "stop_steps": True}, headers=h["ann"]
    )
    assert r.status_code == 200, r.text
    db.rollback()
    new = [n for n in db.scalars(select(Notification)) if n.id not in old]
    toms = [n for n in new if n.user_id == tom.id]
    assert [n.reason for n in toms] == ["mention"], [(n.reason, n.event.kind) for n in toms]
    assert toms[0].event.kind == "member.handed_over"
    # other followers: no item per moved task or stopped step
    vics = [n.event.kind for n in new if n.user_id == vic.id]
    # a project follower gets one item for the handover (not one for its doc, not one per item)
    assert vics == ["member.handed_over"], vics
    kinds = {n.event.kind for n in new if n.user_id != tom.id}
    assert not any(k.endswith(".handed_over") and k != "member.handed_over" for k in kinds)
    assert "step.finished" not in kinds


def test_all_projects_token_keeps_working_in_projects_joined_later(team):
    c, h, db = team["client"], team["h"], team["db"]
    lena = team["lena"]
    r = c.post(
        f"{P}/lab/members/lena/handover", json={"to": "tom", "remove": True}, headers=h["ann"]
    )
    assert r.status_code == 200, r.text
    assert r.json()["tokens_narrowed"] == 1
    db.rollback()
    tok = db.get(ApiToken, _token_id(db, h["lena_all"].token))
    assert tok.revoked_at is None and tok.project_ids is None  # still "all projects"
    assert c.get(f"{P}/lab/tasks", headers=h["lena_all"]).status_code == 404
    assert c.get(f"{P}/other/tasks", headers=h["lena_all"]).status_code == 200
    db.rollback()
    team["add_member"](team["later"], lena, "editor")
    assert c.get(f"{P}/later/tasks", headers=h["lena_all"]).status_code == 200
    doc = db.scalar(select(Doc).where(Doc.title == "Handover: Lena to Tom"))
    assert (
        "1 agent token of Lena no longer works in this project "
        "(it still works in Lena's other projects)." in doc.body
    )


def test_staying_member_all_projects_token_is_named_in_the_doc(team):
    c, h, db = team["client"], team["h"], team["db"]
    r = c.post(f"{P}/lab/members/lena/handover", json={"to": "tom"}, headers=h["ann"])
    assert r.status_code == 200, r.text
    db.rollback()
    tok = db.get(ApiToken, _token_id(db, h["lena_all"].token))
    assert tok.project_ids == [team["other"].id]
    assert c.get(f"{P}/lab/tasks", headers=h["lena_all"]).status_code == 404
    doc = db.scalar(select(Doc).where(Doc.title == "Handover: Lena to Tom"))
    assert "not in projects Lena joins later" in doc.body
    assert "1 agent token of Lena for all projects no longer works" in doc.body


def test_rebuild_into_a_new_database_keeps_the_handover_follows(team):
    from cairn.vault import engine, reader

    c, h, db, tom = team["client"], team["h"], team["db"], team["tom"]
    r = c.post(
        f"{P}/lab/members/lena/handover", json={"to": "tom", "remove": True}, headers=h["ann"]
    )
    assert r.status_code == 200, r.text
    db.rollback()
    project = team["project"]
    pid = project.id

    def toms_follows() -> set[tuple[str, str]]:
        return {
            (f.target_type, f.target_id)
            for f in db.scalars(
                select(Follow).where(Follow.user_id == tom.id, Follow.project_id == pid)
            )
        }

    before = toms_follows()
    held = {
        ("step", team["step"]["id"]),
        ("dataset", team["ds"]["id"]),
        ("finding", team["res"]["id"]),
    }
    assert held <= before
    pdir = engine.project_dir(project.slug)
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.rollback()
    assert db.scalar(select(Follow.id).where(Follow.project_id == pid)) is None
    report = reader.rebuild_project(db, pdir)
    db.commit()
    db.rollback()
    assert report["follows"] >= len(held)
    after = toms_follows()
    assert held <= after
    assert {t for t in before if t[0] in ("task", "doc")} <= after
    # and the open work of Tom still has them
    counts = c.get(f"{P}/lab/members/tom/handover", headers=h["ann"]).json()["counts"]
    assert counts["steps"] == 1 and counts["datasets"] == 1 and counts["results"] == 1


# --------------------------------------------------------------------------- wording


def test_personal_token_on_mcp_names_the_current_page(client, make_user, make_user_token):
    ann = make_user("ann@example.org", "Ann")
    tok = make_user_token(ann)
    r = client.post(
        "/mcp?tools=core",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream", **tok},
    )
    assert r.status_code == 401
    detail = r.json()["detail"]
    assert "Agents & tokens" in detail and "Connect your agent" in detail
    assert "Agents > Connect" not in detail
