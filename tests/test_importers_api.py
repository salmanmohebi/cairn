"""Module H: POST /api/projects/{slug}/import/{kind} (permissions, inputs, dry run, agents)."""

from __future__ import annotations

from sqlalchemy import select

from cairn.models.core import Event
from cairn.models.docs import Meeting
from cairn.models.tasks import Task

MINUTES = (
    "# Kickoff\nDate\nNov 3, 2026\nAttendees\nAda\nNotes\nHello\nAction items\n- Get data - Ada\n"
)


def _url(slug: str, kind: str = "minutes") -> str:
    return f"/api/projects/{slug}/import/{kind}"


def test_list_importers_public_anonymous(anon_client, make_user, make_project):
    u = make_user("ada@example.org")
    p = make_project(u, visibility="public")
    r = anon_client.get(f"/api/projects/{p.slug}/import")
    assert r.status_code == 200
    assert [i["kind"] for i in r.json()] == [
        "minutes",
        "papers",
        "manifest",
        "git",
        "hydra",
        "runs",
    ]


def test_import_json_body(client, login, make_user, make_project, db):
    u = make_user("ada@example.org", "Ada Example")
    p = make_project(u)
    login(client, u)
    r = client.post(_url(p.slug), json={"text": MINUTES})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dry_run"] is False
    assert (body["created"], body["updated"], body["skipped"]) == (2, 0, 0)
    kinds = {(i["type"], i["action"]) for i in body["items"]}
    assert kinds == {("meeting", "created"), ("task", "created")}
    task_item = next(i for i in body["items"] if i["type"] == "task")
    assert task_item["url"] == f"/p/{p.slug}/tasks/1"
    t = db.scalar(select(Task).where(Task.project_id == p.id))
    assert t.assignee_user_id == u.id
    # again: idempotent
    r = client.post(_url(p.slug), json={"text": MINUTES})
    assert (r.json()["created"], r.json()["skipped"]) == (0, 2)


def test_import_file_upload_and_plain_text(client, login, make_user, make_project):
    u = make_user("ada@example.org")
    p = make_project(u)
    login(client, u)
    r = client.post(
        _url(p.slug, "papers"),
        files={
            "file": ("reading.md", b"# Tag\n- https://arxiv.org/abs/2401.01234\n", "text/markdown")
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1
    r = client.post(
        _url(p.slug),
        content=MINUTES.encode(),
        headers={"Content-Type": "text/plain; charset=utf-8"},
    )
    assert r.status_code == 200 and r.json()["created"] == 2


def test_dry_run_saves_nothing(client, login, make_user, make_project, db):
    u = make_user("ada@example.org")
    p = make_project(u)
    login(client, u)
    before = db.query(Event).count()
    r = client.post(_url(p.slug) + "?dry_run=true", json={"text": MINUTES})
    assert r.status_code == 200
    assert r.json()["dry_run"] is True and r.json()["created"] == 2
    db.expire_all()
    assert db.query(Meeting).count() == 0 and db.query(Event).count() == before
    r = client.post(_url(p.slug), json={"text": MINUTES, "options": {"dry_run": True}})
    assert r.json()["dry_run"] is True
    assert db.query(Meeting).count() == 0


def test_bad_input(client, login, make_user, make_project):
    u = make_user("ada@example.org")
    p = make_project(u)
    login(client, u)
    assert client.post(_url(p.slug, "excel"), json={"text": "x"}).status_code == 404
    r = client.post(_url(p.slug), json={"text": "no meetings here"})
    assert r.status_code == 422 and "No meetings found" in r.json()["detail"]
    assert client.post(_url(p.slug), json={"text": "   "}).status_code == 422
    assert client.post(_url(p.slug), json={"nope": 1}).status_code == 422
    r = client.post(_url(p.slug), files={"file": ("x.png", b"\x89PNG\x00\x00\x01", "image/png")})
    assert r.status_code == 415
    r = client.post(_url(p.slug, "manifest"), json={"text": "a: [1"})
    assert r.status_code == 422 and "YAML" in r.json()["detail"]
    r = client.post(_url(p.slug, "git"), json={"text": "not json"})
    assert r.status_code == 422


def test_permissions(
    client, anon_client, login, make_user, make_project, add_member, make_agent_token, new_client
):
    owner = make_user("ada@example.org")
    viewer = make_user("ben@example.org")
    outsider = make_user("cleo@example.org")
    private = make_project(owner)
    public = make_project(owner, visibility="public")
    add_member(private, viewer, "viewer")
    body = {"text": MINUTES}
    # private project: outsiders and anonymous get 404
    assert anon_client.post(_url(private.slug), json=body).status_code == 404
    other = login(new_client(), outsider)
    assert other.post(_url(private.slug), json=body).status_code == 404
    assert other.get(f"/api/projects/{private.slug}/import").status_code == 404
    # public project: anonymous may read but not write
    assert anon_client.post(_url(public.slug), json=body).status_code == 401
    assert other.post(_url(public.slug), json=body).status_code == 403
    # viewer cannot import, read-only token cannot import
    v = login(new_client(), viewer)
    assert v.post(_url(private.slug), json=body).status_code == 403
    ro = make_agent_token(owner, scopes=("read",))
    assert client.post(_url(private.slug), json=body, headers=ro).status_code == 403


def test_agent_actor_recorded(client, make_user, make_project, make_agent_token, db):
    owner = make_user("ada@example.org")
    p = make_project(owner)
    tok = make_agent_token(owner)
    r = client.post(_url(p.slug), json={"text": MINUTES}, headers=tok)
    assert r.status_code == 200
    events = db.scalars(
        select(Event).where(Event.project_id == p.id, Event.payload.is_not(None))
    ).all()
    imported = [e for e in events if (e.payload or {}).get("source") == "import"]
    assert {e.kind for e in imported} == {"meeting.created", "task.created", "import.completed"}
    assert all(e.actor_agent_id == tok.agent_id and e.actor_user_id == owner.id for e in imported)
    m = db.scalar(select(Meeting).where(Meeting.project_id == p.id))
    assert m.created_by_agent_id == tok.agent_id


def test_papers_fetch_through_api(client, login, make_user, make_project, db, monkeypatch):
    from cairn import metadata_fetch as mf

    def fake_fetch(text: str) -> mf.FetchResult:
        ident = mf.parse_identifier(text)
        meta = mf.PaperMeta(title="Fetched Title", authors=["A. Writer"], arxiv_id=ident.value)
        return mf.FetchResult(True, ident, meta, source="arxiv")

    monkeypatch.setattr(mf, "fetch_metadata", fake_fetch)
    u = make_user("ada@example.org")
    p = make_project(u)
    login(client, u)
    r = client.post(
        _url(p.slug, "papers") + "?fetch=true",
        json={"text": "- https://arxiv.org/abs/2401.01234\n"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["title"] == "Fetched Title"
    ev = db.scalar(select(Event).where(Event.kind == "import.completed"))
    assert ev is not None and ev.payload["kind"] == "papers"


def _alias_bomb(levels: int) -> str:
    lines = ["version: 1", "x0: &l0 [a,a,a,a,a,a,a,a,a,a]"]
    for i in range(1, levels):
        lines.append(f"x{i}: &l{i} [" + ",".join([f"*l{i - 1}"] * 10) + "]")
    lines += [
        "datasets:",
        "  - name: B",
        "    slug: b",
        "    card:",
        f"      variables: *l{levels - 1}",
    ]
    return "\n".join(lines) + "\n"


def test_manifest_yaml_alias_bomb_is_refused_fast(client, login, make_user, make_project, db):
    """Regression: a ~500-byte manifest with nested aliases (10^8 values) must be refused quickly
    instead of using all memory/CPU."""
    import time

    u = make_user("ada@example.org")
    p = make_project(u)
    login(client, u)
    text = _alias_bomb(8)
    assert len(text) < 700
    t0 = time.monotonic()
    r = client.post(_url(p.slug, "manifest") + "?dry_run=true", json={"text": text})
    assert r.status_code == 422, r.text
    assert "anchors and aliases" in r.json()["detail"]
    assert time.monotonic() - t0 < 5
    r = client.post(_url(p.slug, "manifest"), json={"text": "version: 1\nx: &a [*a]\n"})
    assert r.status_code == 422, r.text
    # normal anchors (shared defaults) still work
    ok = (
        "version: 1\nlocations:\n  - name: store\n    kind: hpc\n    root: /data\n"
        "defaults: &d {role: input}\ndatasets:\n  - {<<: *d, name: Snow, slug: snow}\n"
    )
    r = client.post(_url(p.slug, "manifest") + "?dry_run=true", json={"text": ok})
    assert r.status_code == 200, r.text
