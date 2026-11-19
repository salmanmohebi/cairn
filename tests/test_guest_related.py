"""Guests must not see titles of hidden items in related-item fields (P9).

Detail and list answers carry related items (evidence, open issues, inputs, links). For a guest
they show only items the guest may see.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from cairn.mcp_server import run_tool
from cairn.models.core import Membership


@pytest.fixture
def lab(db, client, new_client, login, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    gus = make_user("gus@example.org", "Gus")
    p = make_project(ana, "private", slug="lab", name="Lab")
    add_member(p, gus, "guest")
    login(client, ana)
    return {"p": p, "ana": ana, "gus": gus, "owner": client, "guest": login(new_client(), gus)}


def _scopes(db, lab, scopes: list[str]) -> None:
    m = db.scalar(
        select(Membership).where(
            Membership.project_id == lab["p"].id, Membership.user_id == lab["gus"].id
        )
    )
    m.scopes = scopes
    db.commit()


def _ok(r, code: int = 200):
    assert r.status_code == code, r.text
    return r.json()


def _seed(c) -> dict:
    run = _ok(c.post("/api/projects/lab/runs", json={"name": "run-SECRETRUN", "intent": "x"}), 201)
    ds = _ok(c.post("/api/projects/lab/datasets", json={"name": "ds-SECRETDS"}), 201)
    issue = _ok(
        c.post(
            "/api/projects/lab/issues",
            json={"title": "Issue SECRETISSUE", "affects": [{"type": "run", "id": run["id"]}]},
        ),
        201,
    )
    finding = _ok(
        c.post(
            "/api/projects/lab/findings",
            json={
                "title": "Shown",
                "evidence": [{"type": "run", "id": run["id"]}, {"type": "dataset", "id": ds["id"]}],
            },
        ),
        201,
    )
    return {"run": run, "ds": ds, "issue": issue, "finding": finding}


SECRETS = ("SECRETRUN", "SECRETDS", "SECRETISSUE", "SECRETDOC")


def _clean(payload) -> None:
    text = json.dumps(payload)
    for word in SECRETS:
        assert word not in text, f"{word} leaked: {text[:400]}"


def test_guest_finding_hides_hidden_evidence_and_issues(db, lab) -> None:
    s = _seed(lab["owner"])
    # the owner sees everything
    full = _ok(lab["owner"].get(f"/api/projects/lab/findings/{s['finding']['id']}"))
    assert {e["title"] for e in full["evidence"]} == {"run-SECRETRUN", "ds-SECRETDS"}
    assert full["open_issues"]
    _scopes(db, lab, ["results"])
    g = lab["guest"]
    one = _ok(g.get(f"/api/projects/lab/findings/{s['finding']['id']}"))
    assert one["title"] == "Shown"
    assert one["evidence"] == [] and one["open_issues"] == []
    _clean(one)
    _clean(_ok(g.get("/api/projects/lab/findings")))


def test_guest_runs_steps_ideas_submissions_hide_related(db, lab) -> None:
    c = lab["owner"]
    s = _seed(c)
    _ok(
        c.post(
            "/api/projects/lab/links",
            json={
                "src_type": "run",
                "src_id": s["run"]["id"],
                "rel": "derived_from",
                "dst_type": "dataset",
                "dst_id": s["ds"]["id"],
            },
        ),
        201,
    )
    step = _ok(
        c.post(
            "/api/projects/lab/steps",
            json={
                "title": "Shown step",
                "run_id": s["run"]["id"],
                "inputs": [{"type": "dataset", "id": s["ds"]["id"]}],
            },
        ),
        201,
    )
    doc = _ok(c.post("/api/projects/lab/docs", json={"title": "Doc SECRETDOC", "body": "x"}), 201)
    idea = _ok(c.post("/api/projects/lab/ideas", json={"title": "Shown idea"}), 201)
    _ok(
        c.post(
            f"/api/projects/lab/ideas/{idea['number']}/evidence",
            json={"ref": f"doc:{doc['id']}"},
        ),
        201,
    )
    sub = _ok(c.post("/api/projects/lab/submissions", json={"title": "Shown paper"}), 201)
    _ok(
        c.post(
            f"/api/projects/lab/submissions/{sub['id']}/links", json={"ref": f"doc:{doc['id']}"}
        ),
        201,
    )
    _scopes(db, lab, ["runs", "steps", "ideas", "submissions"])
    g = lab["guest"]
    run = _ok(g.get(f"/api/projects/lab/runs/{s['run']['id']}"))
    assert run["name"] == "run-SECRETRUN"  # runs are shared
    run.pop("name")
    for st in run.get("steps", []):
        st.pop("run", None)
    _clean(run)
    runs = _ok(g.get("/api/projects/lab/runs"))
    for item in runs["items"]:
        item.pop("name")
    _clean(runs)
    one_step = _ok(g.get(f"/api/projects/lab/steps/{step['id']}"))
    assert one_step["inputs"] == [] and one_step["open_issues"] == []
    one_step.pop("run", None)
    _clean(one_step)
    steps = _ok(g.get("/api/projects/lab/steps"))
    for item in steps["items"]:
        item.pop("run", None)
    _clean(steps)
    _clean(_ok(g.get(f"/api/projects/lab/ideas/{idea['number']}")))
    _clean(_ok(g.get(f"/api/projects/lab/submissions/{sub['id']}")))


def test_guest_issue_hides_hidden_affected_run(db, lab) -> None:
    s = _seed(lab["owner"])
    _scopes(db, lab, ["issues"])
    g = lab["guest"]
    one = _ok(g.get(f"/api/projects/lab/issues/{s['issue']['number']}"))
    assert one["affects"] == []
    one.pop("title")
    _clean(one)
    items = _ok(g.get("/api/projects/lab/issues"))
    for item in items["items"]:
        item.pop("title")
    _clean(items)


def test_mcp_global_search_hides_guest_hidden_items(db, lab, make_agent_token) -> None:
    lab["owner"].post(
        "/api/projects/lab/docs", json={"title": "Secret budget ZORBLE", "body": "hidden ZORBLE"}
    )
    _ok(lab["owner"].post("/api/projects/lab/findings", json={"title": "Open ZORBLE result"}), 201)
    _scopes(db, lab, ["results"])
    assert _ok(lab["guest"].get("/api/search?q=ZORBLE"))["items"] == [] or all(
        i["type"] != "doc" for i in _ok(lab["guest"].get("/api/search?q=ZORBLE"))["items"]
    )
    tok = make_agent_token(lab["gus"])
    out = run_tool("search", tok.token, query="ZORBLE")
    types = {i["type"] for i in out["items"]}
    assert "doc" not in types
    assert "Secret budget" not in json.dumps(out)
    # the owner still finds both
    own = run_tool("search", make_agent_token(lab["ana"]).token, query="ZORBLE")
    assert {"doc", "finding"} <= {i["type"] for i in own["items"]}


# --------------------------------------------------------------- generated files (decks, status)


def test_decks_and_status_md_need_an_exact_file_share(db, lab, new_client) -> None:
    c = lab["owner"]
    f = _ok(
        c.post("/api/projects/lab/findings", json={"title": "Secret result PLUGH", "body": "b"}),
        201,
    )
    _ok(
        c.post(
            "/api/projects/lab/presentations",
            json={"title": "Group", "source": "refs", "refs": [f"finding:{f['id']}"]},
        ),
        201,
    )
    _ok(c.post("/api/projects/lab/status/pins", json={"ref": f"finding:{f['id']}"}))
    _ok(
        c.put(
            "/api/projects/lab/files/raw",
            json={"path": "notes/free.md", "content": "# Free\n\nOpen note.\n"},
        )
    )
    deck = c.get("/api/projects/lab/files/raw?path=presentations/group.md")
    assert "PLUGH" in deck.text
    # share link of the Files section: free notes yes, decks and status.md no
    share = _ok(
        c.post(
            "/api/projects/lab/shares", json={"target": {"kind": "section", "section": "files"}}
        ),
        201,
    )
    anon = new_client()
    tok = share["token"]
    assert anon.get(f"/api/share/{tok}/items/file/notes/free.md").status_code == 200
    for path in ("presentations/group.md", "status.md"):
        r = anon.get(f"/api/share/{tok}/items/file/{path}")
        assert r.status_code == 404, (path, r.text)
        assert "PLUGH" not in r.text and "plugh" not in r.text
    assert "PLUGH" not in json.dumps(anon.get(f"/api/share/{tok}").json())
    # a guest with the Files section
    _scopes(db, lab, ["files"])
    g = lab["guest"]
    assert g.get("/api/projects/lab/files/raw?path=notes/free.md").status_code == 200
    for path in ("presentations/group.md", "status.md"):
        r = g.get(f"/api/projects/lab/files/raw?path={path}")
        assert r.status_code == 404, (path, r.text)
    tree = json.dumps(_ok(g.get("/api/projects/lab/files/tree")))
    assert "presentations/group.md" not in tree and "status.md" not in tree
    assert _ok(g.get("/api/projects/lab/presentations")) == []
    hits = _ok(g.get("/api/projects/lab/search?q=PLUGH"))
    assert hits["items"] == []
    # the deck shared by name is fine
    _scopes(db, lab, ["files", "file:presentations/group.md"])
    assert g.get("/api/projects/lab/files/raw?path=presentations/group.md").status_code == 200
    assert [d["path"] for d in _ok(g.get("/api/projects/lab/presentations"))] == [
        "presentations/group.md"
    ]


# --------------------------------------------------------------- git commit messages


def test_guest_does_not_see_commit_messages(db, lab, vault_git) -> None:
    from cairn.vault import flush_commits

    vault_git.vault_git_commit_seconds = 5
    c = lab["owner"]
    _ok(c.post("/api/projects/lab/docs", json={"title": "Hidden merger HUSH"}), 201)
    _ok(c.put("/api/projects/lab/files/raw", json={"path": "notes/free.md", "content": "# Free\n"}))
    flush_commits()
    _ok(c.post("/api/projects/lab/docs", json={"title": "Layoffs plan QWERTY"}), 201)
    flush_commits()
    own = _ok(c.get("/api/projects/lab/files/history?path=notes/free.md"))
    assert own["items"] and own["items"][0]["message"] != "Update"
    _scopes(db, lab, ["files"])
    g = lab["guest"]
    hist = _ok(g.get("/api/projects/lab/files/history?path=notes/free.md"))
    assert hist["items"] and all(i["message"] == "Update" for i in hist["items"])
    st = _ok(g.get("/api/projects/lab/vault/status"))
    text = json.dumps(st)
    assert "HUSH" not in text and "QWERTY" not in text and "hush" not in text
    assert st["last_commit"] is None or st["last_commit"]["message"] == ""


# --------------------------------------------------------------- guests in a public project


def test_public_project_says_guest_scopes_do_not_limit(
    db, lab, make_user, make_project, login, new_client
) -> None:
    ana = lab["ana"]
    pub = make_project(ana, "public", slug="open-lab", name="Open lab")
    c = lab["owner"]
    inv = _ok(
        c.post("/api/projects/open-lab/invites", json={"role": "guest", "scopes": ["docs"]}), 201
    )
    assert inv["warning"] and "public" in inv["warning"]
    info = _ok(new_client().get(f"/api/invites/{inv['token']}"))
    assert info["project_public"] is True
    assert _ok(c.get("/api/projects/open-lab/sharing"))["project_public"] is True
    gabi = make_user("gabi@example.org", "Gabi")
    db.add(Membership(project_id=pub.id, user_id=gabi.id, role="guest", scopes=["results"]))
    db.commit()
    rows = {m["user"]["name"]: m for m in _ok(c.get("/api/projects/open-lab/members"))}
    assert rows["Gabi"]["scopes_apply"] is False and rows["Ana"]["scopes_apply"] is True
    # a private project: scopes do limit
    assert _ok(c.get("/api/projects/lab/sharing"))["project_public"] is False
    priv = {m["user"]["name"]: m for m in _ok(c.get("/api/projects/lab/members"))}
    assert priv["Gus"]["scopes_apply"] is True
    inv2 = _ok(c.post("/api/projects/lab/invites", json={"role": "guest", "scopes": ["docs"]}), 201)
    assert inv2["warning"] is None
