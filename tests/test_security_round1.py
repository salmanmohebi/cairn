"""Regression tests for the security findings of the v2 audit, round 1: files that point outside
their project (attachments, comments), guest scope checks, share links of the Files section, and
YAML alias bombs."""

from __future__ import annotations

import json
import time

import pytest
from sqlalchemy import select

from cairn.models import Comment, Membership

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00"
    b"\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def two(db, new_client, make_user, make_project, login):  # noqa: ANN001
    vic = make_user("vic@example.org", "Vic Owner")
    mal = make_user("mal@example.org", "Mal Other")
    victim = make_project(vic, slug="victim", name="Victim")
    evil = make_project(mal, slug="evil", name="Evil")
    return {
        "vic": login(new_client(), vic),
        "mal": login(new_client(), mal),
        "victim": victim,
        "evil": evil,
    }


def _put(c, slug: str, path: str, content: str):  # noqa: ANN001
    cur = c.get(f"/api/projects/{slug}/files/raw", params={"path": path})
    base = cur.json()["sha256"] if cur.status_code == 200 else None
    return c.put(
        f"/api/projects/{slug}/files/raw",
        json={"path": path, "content": content, "base_sha": base},
    )


def test_attachment_file_cannot_leave_the_project_folder(two, settings) -> None:  # noqa: ANN001
    mal = two["mal"]
    vic = two["vic"]
    d = vic.post("/api/projects/victim/docs", json={"title": "V doc", "body": "victim secret"})
    assert d.status_code == 201, d.text
    idea = mal.post("/api/projects/evil/ideas", json={"title": "x"}).json()
    r = mal.post(
        "/api/projects/evil/attachments",
        data={"target_type": "idea", "target_id": idea["id"]},
        files={"file": ("a.png", PNG, "image/png")},
    )
    assert r.status_code == 201, r.text
    for i, rel in enumerate(
        (
            "attachments/../../victim/docs/v-doc.md",
            "attachments/../../../test.db",
            "attachments/../project.md",
        )
    ):
        aid = f"01AAAAAAAAAAAAAAAAAAAAAAA{i}"
        text = (
            "---\ntitle: x\nattachments:\n"
            f"  - id: '{aid}'\n    file: '{rel}'\n    name: x.txt\n    type: text/plain\n"
            "---\n"
        )
        r = _put(mal, "evil", "ideas/0002-x.md", text)
        assert r.status_code in (200, 422), r.text
        got = mal.get(f"/api/projects/evil/attachments/{aid}/download")
        assert got.status_code == 404, rel


def test_comments_file_cannot_take_over_comments_of_another_project(two, db) -> None:  # noqa: ANN001
    vic, mal = two["vic"], two["mal"]
    d = vic.post("/api/projects/victim/docs", json={"title": "V doc", "body": "text"}).json()
    c = vic.post(
        "/api/projects/victim/comments",
        json={"target_type": "doc", "target_id": d["id"], "body": "my comment"},
    )
    assert c.status_code == 201, c.text
    cid = c.json()["id"]
    e = mal.post("/api/projects/evil/docs", json={"title": "E doc", "body": "x"}).json()
    text = (
        "---\ncomments:\n"
        f"  - id: '{cid}'\n    by: mal\n    on: 'doc:{e['id']}'\n    body: PWNED by mal\n"
        "---\n"
    )
    r = _put(mal, "evil", "comments/docs/e-doc.md", text)
    assert r.status_code in (200, 422), r.text
    db.expire_all()
    row = db.get(Comment, cid)
    assert row is not None and row.body == "my comment" and row.target_id == d["id"]
    got = vic.get(
        "/api/projects/victim/comments", params={"target_type": "doc", "target_id": d["id"]}
    )
    assert [x["body"] for x in got.json()["items"]] == ["my comment"]
    # a comment that points at an item of another project is not created either
    text = (
        "---\ncomments:\n"
        f"  - id: '01BBBBBBBBBBBBBBBBBBBBBBB1'\n    by: mal\n    on: 'doc:{d['id']}'\n"
        "    body: moved\n---\n"
    )
    _put(mal, "evil", "comments/docs/e-doc.md", text)
    assert db.get(Comment, "01BBBBBBBBBBBBBBBBBBBBBBB1") is None


# --------------------------------------------------------------------------- guests


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana Owner")
    gus = make_user("gus@example.org", "Gus Guest")
    p = make_project(ana, slug="lab", name="Lab")
    m = add_member(p, gus, "guest")
    owner = login(new_client(), ana)
    return {"p": p, "m": m, "owner": owner, "guest": login(new_client(), gus), "db": db}


def _scopes(lab, scopes: list[str]) -> None:  # noqa: ANN001
    db = lab["db"]
    m = db.scalar(select(Membership).where(Membership.id == lab["m"].id))
    m.scopes = scopes
    db.commit()


def test_guest_cannot_open_lists_with_query_refs(lab) -> None:  # noqa: ANN001
    o, g = lab["owner"], lab["guest"]
    secret = o.post("/api/projects/lab/docs", json={"title": "Plan B", "body": "secret"}).json()
    notes = o.post("/api/projects/lab/docs", json={"title": "Field notes", "body": "ok"}).json()
    o.post("/api/projects/lab/ideas", json={"title": "Secret idea"})
    c = o.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": notes["id"], "body": "a note"},
    ).json()
    _scopes(lab, [f"doc:{notes['id']}"])
    P = "/api/projects/lab"
    assert g.get(f"{P}/docs/{notes['id']}").status_code == 200
    assert g.get(f"{P}/docs").status_code == 404
    assert g.get(f"{P}/docs", params={"type": "doc", "id": notes["id"]}).status_code == 404
    r = g.get(f"{P}/docs/{secret['id']}", params={"type": "doc", "id": notes["id"]})
    assert r.status_code == 404
    r = g.get(f"{P}/docs/{secret['id']}", params={"target_type": "doc", "target_id": notes["id"]})
    assert r.status_code == 404
    assert g.get(f"{P}/ideas", params={"type": "comment", "id": c["id"]}).status_code == 404
    r = g.get(f"{P}/ideas", params={"target_type": "comment", "target_id": c["id"]})
    assert r.status_code == 404
    # the routes that read the item in the query still work
    r = g.get(f"{P}/comments", params={"target_type": "doc", "target_id": notes["id"]})
    assert r.status_code == 200 and [x["body"] for x in r.json()["items"]] == ["a note"]


def test_guest_project_wide_comment_and_attachment_lists_are_filtered(lab) -> None:  # noqa: ANN001
    o, g = lab["owner"], lab["guest"]
    idea = o.post("/api/projects/lab/ideas", json={"title": "Hidden"}).json()
    o.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": idea["id"], "body": "secret comment QQQ"},
    )
    o.post(
        "/api/projects/lab/attachments",
        data={"target_type": "idea", "target_id": idea["id"], "caption": "secret cap"},
        files={"file": ("plot.png", PNG, "image/png")},
    )
    f = o.post("/api/projects/lab/findings", json={"title": "Open result"}).json()
    o.post(
        "/api/projects/lab/comments",
        json={"target_type": "finding", "target_id": f["id"], "body": "visible comment"},
    )
    _scopes(lab, ["results"])
    r = g.get("/api/projects/lab/comments")
    assert r.status_code == 200, r.text
    bodies = [x["body"] for x in r.json()["items"]]
    assert bodies == ["visible comment"] and r.json()["total"] == 1
    r = g.get("/api/projects/lab/attachments")
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["total"] == 0
    # members still see everything
    assert len(o.get("/api/projects/lab/comments").json()["items"]) == 2


def test_guest_with_files_scope_reads_only_what_scopes_show(lab, vault_git) -> None:  # noqa: ANN001
    from cairn.vault import flush_commits

    o, g = lab["owner"], lab["guest"]
    idea = o.post("/api/projects/lab/ideas", json={"title": "Secret idea XYZZY"}).json()
    o.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": idea["id"], "body": "secret comment"},
    )
    r = _put(o, "lab", "notes/free.md", "# Free note\n\nhello\n")
    assert r.status_code == 200, r.text
    flush_commits()
    _scopes(lab, ["files"])
    F = "/api/projects/lab/files"
    paths = {it["path"] for it in g.get(f"{F}/tree").json()["items"]}
    assert "notes/free.md" in paths
    assert not any(p.startswith("comments/") or p.startswith("ideas/") for p in paths)
    assert not any(p.startswith(".cairn") for p in paths)
    assert g.get(f"{F}/raw", params={"path": "notes/free.md"}).status_code == 200
    for path in (
        ".cairn/events.jsonl",
        "comments/ideas/0001-secret-idea-xyzzy.md",
        "comments/ideas/0001-secret-idea-xyzzy.comments.md",
        "ideas/0001-secret-idea-xyzzy.md",
    ):
        assert g.get(f"{F}/raw", params={"path": path}).status_code == 404, path
        assert g.get(f"{F}/history", params={"path": path}).status_code == 404, path
    # an old path of an item file (deleted or renamed) is still an item file
    assert g.get(f"{F}/history", params={"path": "ideas/0009-gone.md"}).status_code == 404
    assert g.get("/api/projects/lab/export.zip").status_code == 403
    assert g.get("/api/projects/lab/vault/status").json()["problems"] == []
    assert o.get("/api/projects/lab/export.zip").status_code == 200


def test_files_share_shows_free_notes_only(lab, anon_client) -> None:  # noqa: ANN001
    o = lab["owner"]
    idea = o.post("/api/projects/lab/ideas", json={"title": "Secret idea", "body": "hidden body"})
    idea = idea.json()
    o.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": idea["id"], "body": "secret comment QQQ"},
    )
    assert _put(o, "lab", "notes/free.md", "# Free note\n\nshared text\n").status_code == 200
    s = o.post(
        "/api/projects/lab/shares", json={"target": {"kind": "section", "section": "files"}}
    ).json()
    view = anon_client.get(f"/api/share/{s['token']}").json()
    assert len(view["items"]) == 1 and view["items"][0]["type"] == "file"
    tok = s["token"]
    assert (
        "shared text"
        in anon_client.get(f"/api/share/{tok}/items/file/notes/free.md").json()["markdown"]
    )
    for path in (
        "ideas/0001-secret-idea.md",
        "comments/ideas/0001-secret-idea.md",
        "comments/ideas/0001-secret-idea.comments.md",
        "project.md",
    ):
        assert anon_client.get(f"/api/share/{tok}/items/file/{path}").status_code == 404, path


def test_shared_result_shows_its_figure(lab, anon_client) -> None:  # noqa: ANN001
    o = lab["owner"]
    f = o.post("/api/projects/lab/findings", json={"title": "Masks help", "body": "text"}).json()
    a = o.post(
        "/api/projects/lab/attachments",
        data={"target_type": "finding", "target_id": f["id"], "caption": "RMSE by month"},
        files={"file": ("plot.png", PNG, "image/png")},
    ).json()
    s = o.post(
        "/api/projects/lab/shares", json={"target": {"kind": "section", "section": "results"}}
    ).json()
    tok = s["token"]
    item = anon_client.get(f"/api/share/{tok}/items/finding/{f['id']}").json()
    assert [x["id"] for x in item["attachments"]] == [a["id"]]
    url = item["attachments"][0]["url"]
    assert f"![RMSE by month]({url})" in item["markdown"]
    got = anon_client.get(url)
    assert got.status_code == 200 and got.content == PNG


# --------------------------------------------------------------------------- YAML alias bomb


def _bomb(levels: int, key: str = "tags") -> str:
    lines = ["---", "a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    for n in range(1, levels + 1):
        refs = ", ".join([f"*a{n - 1}"] * 10)
        lines.append(f"a{n}: &a{n} [{refs}]")
    lines += ["title: x" if key != "title" else "", f"{key}: *a{levels}", "---", ""]
    return "\n".join(x for x in lines if x is not None) + "\n"


def test_yaml_alias_bomb_is_refused_fast(lab) -> None:  # noqa: ANN001
    from cairn.vault.fmt import VaultParseError, parse_file

    with pytest.raises(VaultParseError):
        parse_file(_bomb(7))
    o = lab["owner"]
    t0 = time.monotonic()
    r = _put(o, "lab", "ideas/0001-bomb.md", _bomb(7))
    assert r.status_code == 422, r.text
    r = _put(o, "lab", "notes/bomb.md", _bomb(7, key="title"))
    assert r.status_code == 422, r.text
    assert time.monotonic() - t0 < 5
    # normal anchors (small) still work
    ok = "---\ntitle: x\nbase: &b [a, b]\ntags: *b\n---\n"
    assert parse_file(ok)[0]["tags"] == ["a", "b"]


def test_shared_story_has_the_path_with_zoom(lab, anon_client) -> None:  # noqa: ANN001
    o = lab["owner"]
    P = "/api/projects/lab"
    s1 = o.post(f"{P}/steps", json={"title": "Download data", "stage": "data"}).json()
    s2 = o.post(f"{P}/steps", json={"title": "Secret step", "stage": "data"}).json()
    f = o.post(f"{P}/findings", json={"title": "Secret result"}).json()
    ch = o.post(
        f"{P}/story/chapters",
        json={
            "title": "Get the data ready",
            "stage": "data",
            "summary": "We got the data. See [[finding:" + f["id"] + "]].",
            "status": "done",
            "items": [f"step:{s1['id']}", f"step:{s2['id']}", f"finding:{f['id']}"],
        },
    )
    assert ch.status_code == 201, ch.text
    s = o.post(f"{P}/shares", json={"target": {"kind": "section", "section": "story"}}).json()
    tok = s["token"]
    path = anon_client.get(f"/api/share/{tok}/story")
    assert path.status_code == 200, path.text
    stages = {x["stage"]: x for x in path.json()["stages"]}
    assert stages["data"]["counts"]
    stage = anon_client.get(f"/api/share/{tok}/story/stages/data").json()
    assert [c["title"] for c in stage["chapters"]] == ["Get the data ready"]
    chapter = stage["chapters"][0]
    assert "Secret result" not in json.dumps(stage)
    assert all(not k["url"].startswith("/p/") for k in chapter["key_items"])
    group = anon_client.get(f"/api/share/{tok}/story/groups/{chapter['key']}").json()
    assert group["items"] == [] and group["hidden"] == 3
    assert "Secret" not in json.dumps(group)
    # another share does not show the story
    other = o.post(f"{P}/shares", json={"target": {"kind": "section", "section": "results"}})
    assert anon_client.get(f"/api/share/{other.json()['token']}/story").status_code == 404
