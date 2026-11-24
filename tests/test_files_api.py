"""Module S API: /files (tree, raw, history, at, diff, restore), /vault (status, remote, push,
rebuild), export.zip and import-folder, with roles, path safety and the MCP tools."""

from __future__ import annotations

import io
import os
import zipfile

import pytest
from sqlalchemy import select

from cairn import mcp_server
from cairn.models import Event, Idea, Project, Task
from cairn.vault import engine, flush_commits


@pytest.fixture
def team(client, new_client, make_user, make_project, add_member, login, make_agent_token):  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana Lopez", is_admin=True)
    ed = make_user("ed@example.org", "Ed Stone")
    cid = make_user("cid@example.org", "Cid Comment")
    vic = make_user("vic@example.org", "Vic Brown")
    out = make_user("out@example.org", "Out Sider")
    p = make_project(ana, slug="snow", name="Snow")
    pub = make_project(ana, slug="open", name="Open", visibility="public")
    add_member(p, ed, "editor")
    add_member(p, cid, "commenter")
    add_member(p, vic, "viewer")
    clients = {
        k: login(new_client(), u)
        for k, u in {"ana": ana, "ed": ed, "cid": cid, "vic": vic, "out": out}.items()
    }
    clients["anon"] = new_client()
    return {
        "p": p,
        "pub": pub,
        "ana": ana,
        "ed": ed,
        "c": clients,
        "agent": make_agent_token(ana),
        "ed_agent": make_agent_token(ed),
    }


URL = "/api/projects/snow/files"


def test_tree_lists_files_with_items(team) -> None:  # noqa: ANN001
    c = team["c"]["ana"]
    c.post("/api/projects/snow/ideas", json={"title": "Mask clouds"})
    r = team["c"]["vic"].get(f"{URL}/tree")
    assert r.status_code == 200, r.text
    items = {it["path"]: it for it in r.json()["items"]}
    assert items["ideas"]["kind"] == "dir"
    idea = items["ideas/0001-mask-clouds.md"]
    assert idea["entity"]["type"] == "idea" and "Mask clouds" in idea["entity"]["title"]
    assert items["project.md"]["entity"]["type"] == "project"
    assert r.json()["folder"] is None  # only owners see the server path (bug 22)
    assert team["c"]["ed"].get(f"{URL}/tree").json()["folder"] is None
    assert team["c"]["ed"].get("/api/projects/snow/vault/status").json()["folder"] is None
    assert c.get(f"{URL}/tree").json()["folder"].endswith("/snow")
    assert not any(p == ".git" or p.startswith(".git/") for p in items)


def test_private_project_is_hidden(team) -> None:  # noqa: ANN001
    for who in ("out", "anon"):
        assert team["c"][who].get(f"{URL}/tree").status_code == 404
        assert team["c"][who].get(f"{URL}/raw", params={"path": "project.md"}).status_code == 404
        assert team["c"][who].get("/api/projects/snow/vault/status").status_code == 404
        assert team["c"][who].get("/api/projects/snow/export.zip").status_code == 404


def test_public_project_anonymous_reads(team) -> None:  # noqa: ANN001
    anon = team["c"]["anon"]
    assert anon.get("/api/projects/open/files/tree").status_code == 200
    r = anon.get("/api/projects/open/files/raw", params={"path": "project.md"})
    assert r.status_code == 200 and r.json()["editable"] is False
    st = anon.get("/api/projects/open/vault/status").json()
    assert st["folder"] is None and st["problems"] == []
    assert anon.get("/api/projects/open/export.zip").status_code in (401, 403)
    r = anon.put("/api/projects/open/files/raw", json={"path": "notes/x.md", "content": "hi"})
    assert r.status_code in (401, 403, 404)


@pytest.mark.parametrize(
    "path",
    [
        "../other/project.md",
        "/etc/passwd",
        "ideas/../../x.md",
        ".git/config",
        ".GIT/config",
        ".Git/HEAD",
        ".GIT/logs/HEAD",
        ".git./config",
        "a/./../../b.md",
        "C:/x.md",
        "~/x.md",
        "x\x00.md",
    ],
)
def test_path_traversal_is_refused(team, path) -> None:  # noqa: ANN001
    c = team["c"]["ana"]
    assert c.get(f"{URL}/raw", params={"path": path}).status_code == 400
    assert c.put(f"{URL}/raw", json={"path": path, "content": "x"}).status_code == 400
    assert c.get(f"{URL}/history", params={"path": path}).status_code == 400


def test_symlink_out_of_the_folder_is_refused(team, tmp_path) -> None:  # noqa: ANN001
    secret = tmp_path / "secret.md"
    secret.write_text("secret")
    d = engine.project_dir("snow")
    os.symlink(secret, d / "notes-link.md")
    os.symlink(tmp_path, d / "outside")
    c = team["c"]["ana"]
    assert c.get(f"{URL}/raw", params={"path": "notes-link.md"}).status_code == 400
    assert c.get(f"{URL}/raw", params={"path": "outside/secret.md"}).status_code == 400
    assert c.put(f"{URL}/raw", json={"path": "outside/new.md", "content": "x"}).status_code == 400
    z = zipfile.ZipFile(io.BytesIO(c.get("/api/projects/snow/export.zip").content))
    assert not any("secret" in n or "notes-link" in n for n in z.namelist())


def test_hidden_and_binary_files(team) -> None:  # noqa: ANN001
    c = team["c"]["ana"]
    assert (
        c.put(f"{URL}/raw", json={"path": ".cairn/events.jsonl", "content": "x"}).status_code == 400
    )
    assert c.put(f"{URL}/raw", json={"path": "data.bin", "content": "x"}).status_code == 400
    d = engine.project_dir("snow")
    (d / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    assert c.get(f"{URL}/raw", params={"path": "pic.png"}).status_code == 415
    assert c.get(f"{URL}/raw", params={"path": "nope.md"}).status_code == 404


def test_edit_a_free_file_with_base_sha(team, db) -> None:  # noqa: ANN001
    ed = team["c"]["ed"]
    r = ed.put(f"{URL}/raw", json={"path": "notes/plan.md", "content": "# Plan\n\nStep one.\n"})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["created"] is True
    got = ed.get(f"{URL}/raw", params={"path": "notes/plan.md"}).json()
    assert got["sha256"] == first["sha256"] and got["free"] is True and got["editable"] is True
    # a stale base_sha is a conflict
    r = ed.put(f"{URL}/raw", json={"path": "notes/plan.md", "content": "x", "base_sha": "0" * 64})
    assert r.status_code == 409
    r = ed.put(f"{URL}/raw", json={"path": "notes/plan.md", "content": "y"})
    assert r.status_code == 409  # exists already: base_sha is needed
    r = ed.put(
        f"{URL}/raw",
        json={
            "path": "notes/plan.md",
            "content": "# Plan\n\nStep two.\n",
            "base_sha": first["sha256"],
        },
    )
    assert r.status_code == 200
    ev = db.scalar(select(Event).where(Event.kind == "file.edited"))
    assert ev is not None and ev.actor_user_id == team["ed"].id and ev.entity_id == "notes/plan.md"
    # search finds the free file
    hits = ed.get("/api/projects/snow/search", params={"q": "Step two"}).json()["items"]
    assert any(h.get("entity_type", h.get("type")) == "file" for h in hits)


def test_edit_an_item_file(team, db) -> None:  # noqa: ANN001
    c = team["c"]["ana"]
    t = c.post("/api/projects/snow/tasks", json={"title": "Check"}).json()
    rel = "tasks/0001-check.md"
    got = c.get(f"{URL}/raw", params={"path": rel}).json()
    assert got["entity"]["type"] == "task"
    new = got["content"].replace("status: todo", "status: doing")
    r = c.put(f"{URL}/raw", json={"path": rel, "content": new, "base_sha": got["sha256"]})
    assert r.status_code == 200, r.text
    db.rollback()
    assert db.get(Task, t["id"]).status == "doing"
    ev = db.scalar(select(Event).where(Event.kind == "task.edited_in_file"))
    assert ev.actor_user_id == team["ana"].id  # the editor, not the system actor
    # broken YAML is refused before saving
    cur = c.get(f"{URL}/raw", params={"path": rel}).json()
    r = c.put(
        f"{URL}/raw",
        json={
            "path": rel,
            "content": cur["content"].replace("title: Check", "title: [x"),
            "base_sha": cur["sha256"],
        },
    )
    assert r.status_code == 422 and "line" in r.json()["detail"]
    # a soft problem is saved with a warning
    r = c.put(
        f"{URL}/raw",
        json={
            "path": rel,
            "content": cur["content"].replace("priority: normal", "priority: urgent"),
            "base_sha": cur["sha256"],
        },
    )
    assert r.status_code == 200 and "priority 'urgent' is unknown" in r.json()["warnings"][0]


def test_roles_for_writing(team) -> None:  # noqa: ANN001
    body = {"path": "notes/x.md", "content": "hi"}
    for who in ("cid", "vic"):
        assert team["c"][who].put(f"{URL}/raw", json=body).status_code == 403
        assert team["c"][who].get(f"{URL}/raw", params={"path": "project.md"}).status_code == 200
        assert (
            team["c"][who]
            .post(f"{URL}/restore", json={"path": "project.md", "sha": "abcd"})
            .status_code
            == 403
        )
    assert team["c"]["ed"].put(f"{URL}/raw", json=body).status_code == 200
    # owners only: remote, push, rebuild
    assert (
        team["c"]["ed"]
        .put("/api/projects/snow/vault/remote", json={"remote": "https://github.com/x/y.git"})
        .status_code
        == 403
    )
    assert team["c"]["ed"].post("/api/projects/snow/vault/push").status_code == 403


def test_agent_writes_a_file_over_mcp(team, db) -> None:  # noqa: ANN001
    tok = team["ed_agent"].token
    out = mcp_server.run_tool(
        "write_file", tok, project="snow", path="notes/agent.md", content="# From the agent\n"
    )
    assert out["created"] is True
    ev = db.scalar(select(Event).where(Event.kind == "file.created"))
    assert ev.actor_agent_id == team["ed_agent"].agent_id
    got = mcp_server.run_tool("read_file", tok, project="snow", path="notes/agent.md")
    assert got["content"] == "# From the agent\n"
    listed = mcp_server.run_tool("list_files", tok, project="snow", folder="notes")
    assert [f["path"] for f in listed["files"]] == ["notes/agent.md"]
    with pytest.raises(mcp_server.CairnToolError):
        mcp_server.run_tool("read_file", tok, project="snow", path="../x.md")
    st = mcp_server.run_tool("vault_status", tok, project="snow")
    assert st["exists"] is True


def test_history_diff_and_restore(vault_git, team, db) -> None:  # noqa: ANN001
    c = team["c"]["ana"]
    t = c.post("/api/projects/snow/tasks", json={"title": "Version one"}).json()
    flush_commits()
    c.patch("/api/projects/snow/tasks/1", json={"title": "Version two"})
    flush_commits()
    rel = "tasks/0001-version-one.md"
    h = c.get(f"{URL}/history", params={"path": rel}).json()
    assert h["git"] is True and len(h["items"]) >= 2
    newest, older = h["items"][0], h["items"][1]
    assert newest["author"] == "Ana Lopez"
    at = c.get(f"{URL}/at", params={"path": rel, "sha": older["sha"]}).json()
    assert "title: Version one" in at["content"]
    diff = c.get(
        f"{URL}/diff", params={"path": rel, "from": older["sha"], "to": newest["sha"]}
    ).json()
    assert diff["added"] == 1 and diff["removed"] == 1
    assert any(r["kind"] == "change" and "Version one" in (r["left"] or "") for r in diff["rows"])
    assert "-title: Version one" in diff["unified"]
    r = c.post(f"{URL}/restore", json={"path": rel, "sha": older["sha"]})
    assert r.status_code == 200, r.text
    db.rollback()
    assert db.get(Task, t["id"]).title == "Version one"
    h2 = c.get(f"{URL}/history", params={"path": rel}).json()["items"]
    assert len(h2) == len(h["items"]) + 1
    assert c.get(f"{URL}/at", params={"path": rel, "sha": "nothex!"}).status_code == 400
    assert c.get(f"{URL}/at", params={"path": rel, "sha": "abcdef12"}).status_code == 404


def test_history_without_git(team) -> None:  # noqa: ANN001
    r = team["c"]["ana"].get(f"{URL}/history", params={"path": "project.md"})
    assert r.status_code == 200 and r.json()["git"] is False and r.json()["items"] == []
    st = team["c"]["ana"].get("/api/projects/snow/vault/status").json()
    assert st["git"]["enabled"] is False and st["exists"] is True and st["can_manage"] is True


def test_status_remote_and_push(vault_git, team, tmp_path) -> None:  # noqa: ANN001
    import subprocess

    vault_git.vault_local_remotes = True  # a local bare repo as the remote (tests only)
    c = team["c"]["ana"]
    assert c.post("/api/projects/snow/vault/push").status_code == 400  # no remote yet
    bad = c.put(
        "/api/projects/snow/vault/remote", json={"remote": "https://user:token@github.com/x/y.git"}
    )
    assert bad.status_code == 400
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    r = c.put("/api/projects/snow/vault/remote", json={"remote": str(remote)})
    assert r.status_code == 200 and r.json()["remote"] == str(remote)
    c.post("/api/projects/snow/ideas", json={"title": "Push me"})
    flush_commits()
    r = c.post("/api/projects/snow/vault/push")
    assert r.status_code == 200, r.text
    log = subprocess.run(
        ["git", "-C", str(remote), "log", "--format=%s"], capture_output=True, text=True
    ).stdout
    assert "Push me" in log
    st = c.get("/api/projects/snow/vault/status").json()
    assert st["last_commit"]["sha"] and st["git"]["repo"] is True


def test_export_zip(team) -> None:  # noqa: ANN001
    c = team["c"]["vic"]
    team["c"]["ana"].post("/api/projects/snow/ideas", json={"title": "Zip me"})
    r = c.get("/api/projects/snow/export.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "snow/project.md" in names and "snow/ideas/0001-zip-me.md" in names
    assert not any("/.git/" in n for n in names)


def test_import_folder(team, db, tmp_path) -> None:  # noqa: ANN001
    import shutil

    c = team["c"]["ana"]
    c.post("/api/projects/snow/ideas", json={"title": "Travel"})
    src = tmp_path / "copy"
    shutil.copytree(engine.project_dir("snow"), src)
    # a copy of a project of this server: refused with a clear message
    r = c.post("/api/projects/import-folder", json={"path": str(src), "slug": "snow-copy"})
    assert r.status_code == 400 and "exist" in r.json()["detail"]
    assert (
        team["c"]["ed"].post("/api/projects/import-folder", json={"path": str(src)}).status_code
        == 403
    )
    # a folder from another server: it becomes a project
    other = tmp_path / "other"
    (other / "ideas").mkdir(parents=True)
    (other / "project.md").write_text(
        "---\ntitle: Glacier study\nslug: glacier\nvisibility: private\nmembers:\n"
        f'  - handle: ana\n    name: Ana Lopez\n    role: owner\n    user_id: "{team["ana"].id}"\n'
        '  - handle: zed\n    name: Zed Remote\n    role: editor\n    user_id: "01UNKNOWNUSER0000000000000"\n'
        'id: "01NEWPROJECTID0000000000000"\ncairn_type: project\n---\n\nStart here text.\n'
    )
    (other / "ideas" / "melt.md").write_text(
        "---\ntitle: Melt rates\ncreated_by: ana\n---\n\nFaster in May.\n"
    )
    r = c.post("/api/projects/import-folder", json={"path": str(other)})
    assert r.status_code == 201, r.text
    assert r.json()["slug"] == "glacier"
    db.rollback()
    p2 = db.scalar(select(Project).where(Project.slug == "glacier"))
    assert (
        p2 is not None
        and p2.id == "01NEWPROJECTID0000000000000"
        and p2.start_here == "Start here text."
    )
    ideas = list(db.scalars(select(Idea).where(Idea.project_id == p2.id)))
    assert [(i.title, i.number, i.created_by_user_id) for i in ideas] == [
        ("Melt rates", 1, team["ana"].id)
    ]
    assert c.get("/api/projects/glacier/files/tree").status_code == 200
    assert (
        c.post("/api/projects/import-folder", json={"path": str(tmp_path / "nope")}).status_code
        == 400
    )


def test_file_of_entity(team) -> None:  # noqa: ANN001
    c = team["c"]["vic"]
    idea = team["c"]["ana"].post("/api/projects/snow/ideas", json={"title": "Where"}).json()
    r = c.get(f"{URL}/entity", params={"type": "idea", "id": idea["id"]})
    assert r.status_code == 200 and r.json()["path"] == "ideas/0001-where.md"
    assert c.get(f"{URL}/entity", params={"type": "idea", "id": "nope"}).status_code == 404
