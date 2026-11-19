"""Module K (GitHub): token, repos, sync with ETag, items, commits <-> steps, create and import
GitHub issues, tracks links, permissions, MCP tools, vault serializer, scheduler.

GitHub is faked with httpx.MockTransport (FakeGitHub below); there is no network.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from cairn import entities
from cairn import github as gh
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import (
    Event,
    GhCommit,
    GhItem,
    Issue,
    Link,
    Membership,
    Repo,
    Step,
    Task,
    UserSecret,
)

GOOD = "ghp_goodtoken0000lena1234"
TOM = "ghp_goodtoken0000tom56789"
SHA1 = "a" * 7 + "1" * 33
SHA2 = "b" * 7 + "2" * 33


def _issue(
    n: int,
    title: str,
    *,
    state: str = "open",
    labels=(),
    pr: bool = False,
    merged: bool = False,
    body: str = "",
    updated: str = "2026-11-10T10:00:00Z",
) -> dict:
    raw: dict[str, Any] = {
        "number": n,
        "title": title,
        "state": state,
        "labels": [{"name": x} for x in labels],
        "assignees": [{"login": "lena-gh"}],
        "user": {"login": "tom-gh"},
        "body": body,
        "comments": 2,
        "html_url": f"https://github.com/example-lab/snow-model/{'pull' if pr else 'issues'}/{n}",
        "created_at": "2026-11-01T09:00:00Z",
        "updated_at": updated,
        "closed_at": "2026-11-11T09:00:00Z" if state == "closed" else None,
    }
    if pr:
        raw["pull_request"] = {"merged_at": "2026-11-11T09:00:00Z" if merged else None}
    return raw


class FakeGitHub:
    """A tiny in-memory GitHub REST API."""

    def __init__(self) -> None:
        self.users = {GOOD: "lena-gh", TOM: "tom-gh"}
        self.repos: dict[str, dict[str, Any]] = {
            "example-lab/snow-model": {
                "owner": {"login": "example-lab"},
                "name": "snow-model",
                "description": "A small snow model",
                "private": False,
                "html_url": "https://github.com/example-lab/snow-model",
                "default_branch": "main",
                "stargazers_count": 3,
                "open_issues_count": 2,
            },
            "example-lab/secret-model": {
                "owner": {"login": "example-lab"},
                "name": "secret-model",
                "description": "Private",
                "private": True,
                "html_url": "https://github.com/example-lab/secret-model",
                "default_branch": "dev",
            },
        }
        self.issues: dict[str, list[dict[str, Any]]] = {
            "example-lab/snow-model": [
                _issue(
                    1, "Masks are shifted", labels=["bug", "cairn"], body="The mask is off by one."
                ),
                _issue(2, "Add docs", state="closed"),
                _issue(3, "Faster loader", pr=True),
                _issue(4, "Old PR", pr=True, state="closed", merged=True),
            ],
            "example-lab/secret-model": [_issue(7, "Secret bug")],
        }
        self.commits: dict[str, list[dict[str, Any]]] = {
            "example-lab/snow-model": [
                {
                    "sha": SHA1,
                    "html_url": f"https://github.com/example-lab/snow-model/commit/{SHA1}",
                    "author": {"login": "lena-gh"},
                    "commit": {
                        "message": "Fix mask shift\n\nLong text",
                        "author": {"name": "Lena", "date": "2026-11-12T08:00:00Z"},
                    },
                },
                {
                    "sha": SHA2,
                    "html_url": f"https://github.com/example-lab/snow-model/commit/{SHA2}",
                    "author": None,
                    "commit": {
                        "message": "First commit",
                        "author": {"name": "Tom", "date": "2026-11-02T08:00:00Z"},
                    },
                },
            ],
            "example-lab/secret-model": [],
        }
        self.readme = {"example-lab/snow-model": "# Snow model\n\nHello."}
        self.releases = {
            "example-lab/snow-model": [
                {
                    "tag_name": "v0.1",
                    "name": "First",
                    "html_url": "https://github.com/example-lab/snow-model/releases/v0.1",
                    "published_at": "2026-11-05T00:00:00Z",
                }
            ]
        }
        self.requests: list[httpx.Request] = []
        self.created: list[dict[str, Any]] = []
        self.rate_limited = False
        self.down = False

    # helpers
    def calls(self, method: str, path_part: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and path_part in r.url.path]

    def _json(self, request: httpx.Request, data: Any, status: int = 200) -> httpx.Response:
        body = json.dumps(data, sort_keys=True)
        etag = '"' + hashlib.sha1(body.encode()).hexdigest() + '"'
        if request.method == "GET" and request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"etag": etag})
        return httpx.Response(
            status, content=body, headers={"etag": etag, "content-type": "application/json"}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        if self.rate_limited:
            return httpx.Response(
                403,
                json={"message": "API rate limit exceeded"},
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1893456000"},
            )
        auth = request.headers.get("authorization", "")
        token = auth.removeprefix("Bearer ") if auth else None
        if token is not None and token not in self.users:
            return httpx.Response(401, json={"message": "Bad credentials"})
        parts = request.url.path.strip("/").split("/")
        if parts == ["user"]:
            if token is None:
                return httpx.Response(401, json={"message": "Requires authentication"})
            return httpx.Response(
                200, json={"login": self.users[token]}, headers={"x-oauth-scopes": "repo, read:org"}
            )
        if parts[0] != "repos" or len(parts) < 3:
            return httpx.Response(404, json={"message": "Not Found"})
        key = f"{parts[1]}/{parts[2]}"
        meta = self.repos.get(key)
        if meta is None or (meta.get("private") and token is None):
            return httpx.Response(404, json={"message": "Not Found"})
        rest = parts[3:]
        if not rest:
            return self._json(request, meta)
        if rest == ["issues"] and request.method == "GET":
            page = int(request.url.params.get("page", "1"))
            return self._json(request, self.issues.get(key, []) if page == 1 else [])
        if rest == ["issues"] and request.method == "POST":
            if token is None:
                return httpx.Response(401, json={"message": "Requires authentication"})
            data = json.loads(request.content)
            n = max([i["number"] for i in self.issues[key]] + [0]) + 1
            raw = _issue(n, data["title"], body=data.get("body", ""))
            raw["user"] = {"login": self.users[token]}
            self.issues[key].insert(0, raw)
            self.created.append({"token": token, **data, "number": n})
            return httpx.Response(201, json=raw)
        if rest == ["commits"]:
            return self._json(request, self.commits.get(key, []))
        if rest == ["readme"]:
            if key not in self.readme:
                return httpx.Response(404, json={"message": "Not Found"})
            text = self.readme[key]
            etag = '"r' + hashlib.sha1(text.encode()).hexdigest() + '"'
            if request.headers.get("if-none-match") == etag:
                return httpx.Response(304, headers={"etag": etag})
            return httpx.Response(200, text=text, headers={"etag": etag})
        if rest == ["releases"]:
            return self._json(request, self.releases.get(key, []))
        return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture
def fake(monkeypatch) -> FakeGitHub:
    f = FakeGitHub()
    monkeypatch.setattr(gh, "TRANSPORT", httpx.MockTransport(f.handler))
    return f


@pytest.fixture
def team(db, make_user, make_project, add_member, new_client, login):
    lena = make_user("lena@example.org", "Lena Example")
    tom = make_user("tom@example.org", "Tom")
    cid = make_user("cid@example.org", "Cid")
    vic = make_user("vic@example.org", "Vic")
    gus = make_user("gus@example.org", "Gus")
    out_ = make_user("out@example.org", "Out")
    p = make_project(lena, "private", slug="lab")
    add_member(p, tom, "editor")
    add_member(p, cid, "commenter")
    add_member(p, vic, "viewer")
    add_member(p, gus, "guest")
    clients = {}
    for name, user in (
        ("lena", lena),
        ("tom", tom),
        ("cid", cid),
        ("vic", vic),
        ("gus", gus),
        ("out", out_),
    ):
        clients[name] = login(new_client(), user)
    return {
        "p": p,
        "users": {"lena": lena, "tom": tom, "cid": cid, "vic": vic, "gus": gus, "out": out_},
        **clients,
    }


def _connect(c, slug="lab", repo="example-lab/snow-model", **extra):
    r = c.post(
        f"/api/projects/{slug}/repos", json={"repo": repo, "why": "The model code.", **extra}
    )
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- unit


def test_parse_repo_spec_and_keys() -> None:
    assert gh.parse_repo_spec("example-lab/snow-model") == ("example-lab", "snow-model")
    assert gh.parse_repo_spec("https://github.com/Ex/r.git") == ("Ex", "r")
    assert gh.parse_repo_spec("git@github.com:Ex/r.git") == ("Ex", "r")
    assert gh.parse_repo_spec("https://github.com/Ex/r/issues/3?x=1") == ("Ex", "r")
    for bad in ("bad", "a/b/c", "https://github.com/a", "", "../x"):
        with pytest.raises(ValueError):
            gh.parse_repo_spec(bad)
    assert gh.parse_item_key("Ex/r#12") == ("Ex", "r", 12)
    with pytest.raises(ValueError):
        gh.parse_item_key("Ex/r")
    assert gh.commit_matches(SHA1, SHA1[:7]) and gh.commit_matches(SHA1, SHA1)
    assert not gh.commit_matches(SHA1, SHA1[:6]) and not gh.commit_matches(SHA1, SHA2[:10])


def test_error_messages() -> None:
    def resp(status, **kw):
        return httpx.Response(
            status, request=httpx.Request("GET", "https://api.github.com/x"), **kw
        )

    e = gh.error_for(
        resp(
            403, json={"message": "API rate limit exceeded"}, headers={"x-ratelimit-remaining": "0"}
        )
    )
    assert e.kind == "rate_limit" and "rate limit" in e.message
    assert gh.error_for(resp(401, json={})).kind == "auth"
    assert gh.error_for(resp(404, json={})).kind == "not_found"
    assert gh.error_for(resp(422, json={"message": "Validation Failed"})).kind == "invalid"
    assert gh.error_for(resp(503)).kind == "error"


def test_html_url_for_enterprise(settings) -> None:
    assert gh.html_base_url(settings) == "https://github.com"
    settings.github_api_url = "https://git.example.org/api/v3"
    assert gh.html_base_url(settings) == "https://git.example.org"
    assert gh.api_base_url(settings) == "https://git.example.org/api/v3"


# --------------------------------------------------------------------------- token


def test_token_save_test_delete_and_never_returned(team, fake, db) -> None:
    c = team["lena"]
    assert c.get("/api/me/github").json()["connected"] is False
    r = c.put("/api/me/github", json={"token": GOOD})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["connected"] and body["login"] == "lena-gh" and body["last4"] == GOOD[-4:]
    assert body["scopes"] == ["repo", "read:org"] and body["token_kind"] == "classic"
    assert GOOD not in r.text and GOOD not in c.get("/api/me/github").text
    row = db.scalar(select(UserSecret).where(UserSecret.user_id == team["users"]["lena"].id))
    assert row is not None and GOOD not in row.ciphertext and row.kind == "github"
    assert gh.token_for_user(db, team["users"]["lena"].id) == GOOD
    # test again
    r = c.post("/api/me/github/test")
    assert r.status_code == 200 and r.json()["error"] == "" and r.json()["checked_at"]
    # a bad token is not saved
    r = c.put("/api/me/github", json={"token": "ghp_wrongwrongwrong"})
    assert r.status_code == 400
    assert c.get("/api/me/github").json()["last4"] == GOOD[-4:]
    assert c.delete("/api/me/github").status_code == 204
    assert c.get("/api/me/github").json()["connected"] is False
    assert c.post("/api/me/github/test").status_code == 404


def test_token_saved_with_note_when_github_unreachable(team, fake) -> None:
    fake.down = True
    r = team["lena"].put("/api/me/github", json={"token": GOOD})
    assert r.status_code == 200
    assert "not checked" in r.json()["error"]


def test_token_needs_a_person(team, fake, anon_client, make_agent_token, client) -> None:
    assert anon_client.get("/api/me/github").status_code == 401
    assert anon_client.put("/api/me/github", json={"token": GOOD}).status_code == 401
    h = make_agent_token(team["users"]["lena"])
    assert client.put("/api/me/github", json={"token": GOOD}, headers=h).status_code == 403
    assert client.get("/api/me/github", headers=h).status_code == 200
    ro = make_agent_token(team["users"]["lena"], scopes=("read",), agent_name="reader")
    assert client.put("/api/me/github", json={"token": GOOD}, headers=ro).status_code == 403


# --------------------------------------------------------------------------- repos


def test_connect_repo_syncs_and_records(team, fake, db) -> None:
    team["lena"].put("/api/me/github", json={"token": GOOD})
    out = _connect(team["lena"])
    assert out["ok"] and out["new_items"] == 4 and out["commits"] == 2
    repo = out["repo"]
    assert repo["key"] == "example-lab/snow-model" and repo["default_branch"] == "main"
    assert repo["description"] == "A small snow model" and repo["private"] is False
    assert repo["readme"].startswith("# Snow model") and repo["releases"][0]["tag"] == "v0.1"
    assert repo["counts"] == {
        "open_issues": 1,
        "closed_issues": 1,
        "open_prs": 1,
        "closed_prs": 1,
        "commits": 2,
    }
    assert repo["connected_by"]["name"] == "Lena Example" and repo["reads_with_token"] is True
    assert repo["cairn_url"] == "/p/lab/repos/example-lab/snow-model"
    # the connecting user's token was used
    assert (
        fake.calls("GET", "/repos/example-lab/snow-model")[0].headers["authorization"]
        == f"Bearer {GOOD}"
    )
    ev = db.scalar(select(Event).where(Event.kind == "repo.connected"))
    assert ev is not None and ev.entity_type == "repo"
    hits = team["lena"].get("/api/projects/lab/search", params={"q": "snow"})
    if hits.status_code == 200:
        assert any(
            h.get("entity_type", h.get("type")) == "repo"
            for h in hits.json().get("items", hits.json() if isinstance(hits.json(), list) else [])
        )
    # duplicate (any case) -> 409
    r = team["tom"].post(
        "/api/projects/lab/repos", json={"repo": "https://github.com/Example-Lab/Snow-Model"}
    )
    assert r.status_code == 409
    # list and get
    lst = team["vic"].get("/api/projects/lab/repos").json()
    assert [x["key"] for x in lst] == ["example-lab/snow-model"]
    assert team["vic"].get("/api/projects/lab/repos/Example-Lab/snow-model").status_code == 200


def test_connect_public_repo_without_token_and_errors(team, fake) -> None:
    out = _connect(team["tom"], sync=False)
    assert out["repo"]["reads_with_token"] is False and out["repo"]["counts"]["open_issues"] == 0
    assert "authorization" not in fake.calls("GET", "/repos/example-lab/snow-model")[0].headers
    r = team["tom"].post("/api/projects/lab/repos", json={"repo": "example-lab/nothing"})
    assert r.status_code == 404 and "cannot find" in r.json()["detail"]
    r = team["tom"].post("/api/projects/lab/repos", json={"repo": "example-lab/secret-model"})
    assert r.status_code == 404 and "token" in r.json()["detail"]
    r = team["tom"].post("/api/projects/lab/repos", json={"repo": "not a repo"})
    assert r.status_code == 422


def test_connect_when_github_is_down_keeps_repo_with_error(team, fake) -> None:
    fake.down = True
    out = _connect(team["tom"])
    assert out["ok"] is False and "Cannot reach GitHub" in out["error"]
    assert out["repo"]["last_error"]
    fake.down = False
    r = team["tom"].post("/api/projects/lab/repos/example-lab/snow-model/sync")
    assert r.status_code == 200 and r.json()["ok"] and r.json()["repo"]["last_error"] == ""


def test_repo_roles(team, fake, anon_client, db) -> None:
    body = {"repo": "example-lab/snow-model"}
    for who in ("cid", "vic", "gus", "out"):
        r = team[who].post("/api/projects/lab/repos", json=body)
        assert r.status_code in (403, 404), (who, r.status_code)
    assert team["out"].get("/api/projects/lab/repos").status_code == 404
    assert anon_client.get("/api/projects/lab/repos").status_code == 404
    _connect(team["tom"])
    # a guest sees repos only when "repos" is in their scopes (module L)
    assert (
        team["gus"].get("/api/projects/lab/repos/example-lab/snow-model/items").status_code == 404
    )
    m = db.scalar(select(Membership).where(Membership.user_id == team["users"]["gus"].id))
    m.scopes = ["repos"]
    db.commit()
    for who in ("vic", "gus", "cid"):
        assert (
            team[who].get("/api/projects/lab/repos/example-lab/snow-model/items").status_code == 200
        )
        assert (
            team[who].post("/api/projects/lab/repos/example-lab/snow-model/sync").status_code == 403
        )
        assert team[who].delete("/api/projects/lab/repos/example-lab/snow-model").status_code == 403
        r = team[who].patch("/api/projects/lab/repos/example-lab/snow-model", json={"why": "x"})
        assert r.status_code == 403
    assert (
        anon_client.post("/api/projects/lab/repos/example-lab/snow-model/sync").status_code == 404
    )


def test_public_project_hides_private_github_repo_from_outsiders(
    team, fake, anon_client, make_project, login, new_client, db
) -> None:
    lena = team["users"]["lena"]
    pub = make_project(lena, "public", slug="open-lab")
    team["lena"].put("/api/me/github", json={"token": GOOD})
    _connect(team["lena"], slug="open-lab")
    out = _connect(team["lena"], slug="open-lab", repo="example-lab/secret-model")
    assert out["repo"]["private"] is True and out["repo"]["default_branch"] == "dev"
    # anonymous: both repos are listed, the private one without details
    lst = {x["key"]: x for x in anon_client.get("/api/projects/open-lab/repos").json()}
    assert lst["example-lab/secret-model"]["hidden"] is True
    assert lst["example-lab/secret-model"]["description"] == ""
    assert lst["example-lab/snow-model"]["hidden"] is False
    assert (
        anon_client.get("/api/projects/open-lab/repos/example-lab/snow-model/items").status_code
        == 200
    )
    r = anon_client.get("/api/projects/open-lab/repos/example-lab/secret-model/items")
    assert r.status_code == 404 and "private on GitHub" in r.json()["detail"]
    assert (
        anon_client.get("/api/projects/open-lab/repos/example-lab/secret-model/commits").status_code
        == 404
    )
    assert (
        anon_client.get("/api/projects/open-lab/repos/example-lab/secret-model/items/7").status_code
        == 404
    )
    assert (
        team["out"].get("/api/projects/open-lab/repos/example-lab/secret-model/items").status_code
        == 404
    )
    # the entity resolver (wikilink chips) hides cached issues of the private repo too
    ent = "/api/projects/open-lab/entities/gh/example-lab%2Fsecret-model%237"
    r = anon_client.get(ent, params={"soft": "true"})
    assert r.status_code == 200 and r.json()["found"] is False
    assert "Secret bug" not in r.text
    assert anon_client.get(ent).status_code == 404
    r = team["lena"].get(ent, params={"soft": "true"})
    assert r.json()["found"] is not False and "Secret bug" in r.json()["title"]
    # members see everything
    items = team["lena"].get("/api/projects/open-lab/repos/example-lab/secret-model/items").json()
    assert [i["number"] for i in items["items"]] == [7]
    # anonymous cannot write
    assert anon_client.post("/api/projects/open-lab/repos", json={"repo": "x/y"}).status_code == 401
    assert pub.visibility == "public"


def test_patch_and_disconnect(team, fake, db) -> None:
    _connect(team["lena"])
    team["tom"].put("/api/me/github", json={"token": TOM})
    r = team["tom"].patch(
        "/api/projects/lab/repos/example-lab/snow-model",
        json={
            "why": "New why",
            "default_branch": "dev",
            "auto_import_label": " cairn ",
            "use_my_token": True,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["why"] == "New why" and body["default_branch"] == "dev"
    assert body["auto_import_label"] == "cairn" and body["connected_by"]["name"] == "Tom"
    ev = db.scalar(select(Event).where(Event.kind == "repo.updated"))
    assert ev is not None and set(ev.payload["changed"]) >= {
        "why",
        "default_branch",
        "auto_import_label",
    }
    r = team["tom"].patch(
        "/api/projects/lab/repos/example-lab/snow-model", json={"auto_import_label": ""}
    )
    assert r.json()["auto_import_label"] == ""
    # sync now uses Tom's token and the new branch
    team["tom"].post("/api/projects/lab/repos/example-lab/snow-model/sync")
    commit_call = fake.calls("GET", "/commits")[-1]
    assert commit_call.headers["authorization"] == f"Bearer {TOM}"
    assert commit_call.url.params["sha"] == "dev"
    assert team["tom"].delete("/api/projects/lab/repos/example-lab/snow-model").status_code == 204
    db.rollback()
    assert db.scalar(select(Repo)) is None
    assert db.scalar(select(GhItem)) is None and db.scalar(select(GhCommit)) is None
    assert db.scalar(select(Event).where(Event.kind == "repo.disconnected")) is not None
    assert team["tom"].get("/api/projects/lab/repos/example-lab/snow-model").status_code == 404


def test_archived_project_refuses_writes(team, fake, db) -> None:
    _connect(team["lena"])
    p = team["p"]
    db.refresh(p)
    p.archived_at = datetime.now(UTC)
    db.commit()
    assert (
        team["tom"].post("/api/projects/lab/repos/example-lab/snow-model/sync").status_code == 409
    )
    assert (
        team["tom"].post("/api/projects/lab/repos", json={"repo": "example-lab/other"}).status_code
        == 409
    )


# --------------------------------------------------------------------------- sync


def test_sync_uses_etags_and_shows_rate_limit(team, fake, db) -> None:
    team["lena"].put("/api/me/github", json={"token": GOOD})
    _connect(team["lena"])
    n_before = len(fake.requests)
    r = team["lena"].post("/api/projects/lab/repos/example-lab/snow-model/sync")
    assert r.status_code == 200 and r.json()["ok"]
    assert r.json()["new_items"] == 0 and r.json()["updated_items"] == 0  # all 304
    new_calls = fake.requests[n_before:]
    assert all(c.headers.get("if-none-match") for c in new_calls)
    # a change upstream
    fake.issues["example-lab/snow-model"][0]["state"] = "closed"
    fake.issues["example-lab/snow-model"].insert(
        0, _issue(5, "New one", updated="2026-11-15T00:00:00Z")
    )
    r = team["lena"].post("/api/projects/lab/repos/example-lab/snow-model/sync").json()
    assert r["new_items"] == 1 and r["updated_items"] == 4
    items = (
        team["lena"]
        .get("/api/projects/lab/repos/example-lab/snow-model/items", params={"state": "closed"})
        .json()
    )
    assert {i["number"] for i in items["items"]} == {1, 2}
    # rate limit: shown clearly, cache kept
    fake.rate_limited = True
    r = team["lena"].post("/api/projects/lab/repos/example-lab/snow-model/sync").json()
    assert r["ok"] is False and "rate limit" in r["error"] and "resets at" in r["error"]
    repo = team["lena"].get("/api/projects/lab/repos/example-lab/snow-model").json()
    assert "rate limit" in repo["last_error"] and repo["counts"]["open_issues"] == 1


def test_sync_with_revoked_token_says_so(team, fake) -> None:
    team["lena"].put("/api/me/github", json={"token": GOOD})
    _connect(team["lena"])
    del fake.users[GOOD]
    r = team["lena"].post("/api/projects/lab/repos/example-lab/snow-model/sync").json()
    assert r["ok"] is False and "did not accept the token" in r["error"]


def test_item_filters(team, fake) -> None:
    _connect(team["tom"])
    base = "/api/projects/lab/repos/example-lab/snow-model/items"
    c = team["vic"]
    assert [i["number"] for i in c.get(base).json()["items"]] == [1]
    assert {i["number"] for i in c.get(base, params={"state": "all"}).json()["items"]} == {1, 2}
    prs = c.get(base, params={"kind": "pr", "state": "all"}).json()["items"]
    assert {(i["number"], i["state"]) for i in prs} == {(3, "open"), (4, "merged")}
    assert [
        i["number"] for i in c.get(base, params={"kind": "pr", "state": "merged"}).json()["items"]
    ] == [4]
    assert [
        i["number"] for i in c.get(base, params={"state": "all", "q": "docs"}).json()["items"]
    ] == [2]
    assert [
        i["number"] for i in c.get(base, params={"state": "all", "q": "#2"}).json()["items"]
    ] == [2]
    assert [i["number"] for i in c.get(base, params={"label": "bug"}).json()["items"]] == [1]
    one = c.get(f"{base}/1").json()
    assert one["body"] == "The mask is off by one." and one["labels"] == ["bug", "cairn"]
    assert one["key"] == "example-lab/snow-model#1" and one["cairn_url"].endswith("?item=1")
    assert c.get(f"{base}/99").status_code == 404


# --------------------------------------------------------------------------- commits <-> steps


def test_commits_show_logged_steps_and_step_shows_commit(team, fake, db, actor_for) -> None:
    _connect(team["tom"])
    p = team["p"]
    step = Step(
        project_id=p.id,
        title="Fixed the mask",
        git_commit=SHA1[:9],
        status="done",
        **actor_for(team["users"]["tom"]).creator_fields(),
    )
    other = Step(
        project_id=p.id,
        title="Unrelated",
        git_commit="ffffffff",
        status="done",
        **actor_for(team["users"]["tom"]).creator_fields(),
    )
    db.add_all([step, other])
    db.commit()
    commits = team["vic"].get("/api/projects/lab/repos/example-lab/snow-model/commits").json()
    assert [c["short_sha"] for c in commits] == [SHA1[:7], SHA2[:7]]
    assert commits[0]["title"] == "Fix mask shift" and commits[0]["author"] == "lena-gh"
    assert [s["id"] for s in commits[0]["steps"]] == [step.id] and commits[1]["steps"] == []
    tr = (
        team["vic"]
        .get("/api/projects/lab/github/tracked", params={"type": "step", "id": step.id})
        .json()
    )
    assert tr["items"] == [] and tr["commits"][0]["sha"] == SHA1
    assert tr["commits"][0]["repo"] == "example-lab/snow-model"


# --------------------------------------------------------------------------- create GitHub issues


def _cairn_issue(db, p, user, actor_for, title="Mask bug") -> Issue:
    issue = Issue(
        project_id=p.id,
        number=1,
        title=title,
        body="Masks are shifted by one cell.",
        **actor_for(user).creator_fields(),
    )
    db.add(issue)
    db.commit()
    return issue


def test_create_github_issue_from_cairn_issue(team, fake, db, actor_for) -> None:
    _connect(team["lena"])
    issue = _cairn_issue(db, team["p"], team["users"]["lena"], actor_for)
    c = team["tom"]
    d = c.get("/api/projects/lab/github/draft", params={"type": "issue", "id": issue.id}).json()
    assert d["title"] == "Mask bug" and "Masks are shifted" in d["body"]
    assert d["back_link"] == "http://testserver/p/lab/issues/1" and d["back_link"] in d["body"]
    payload = {
        "repo": "example-lab/snow-model",
        "title": d["title"],
        "body": d["body"],
        "link_to": {"type": "issue", "id": issue.id},
    }
    # without a token: clear message
    r = c.post("/api/projects/lab/github/issues", json=payload)
    assert r.status_code == 400 and "Account settings" in r.json()["detail"]
    c.put("/api/me/github", json={"token": TOM})
    r = c.post("/api/projects/lab/github/issues", json=payload)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["item"]["key"] == "example-lab/snow-model#5" and out["item"]["state"] == "open"
    assert out["linked"]["type"] == "issue"
    # created with the acting user's token, back-link once
    assert fake.created[-1]["token"] == TOM
    assert fake.created[-1]["body"].count("http://testserver/p/lab/issues/1") == 1
    link = db.scalar(select(Link).where(Link.rel == "tracks"))
    assert (link.src_type, link.src_id, link.dst_type, link.dst_id) == (
        "issue",
        issue.id,
        "github_issue",
        "example-lab/snow-model#5",
    )
    assert db.scalar(select(Event).where(Event.kind == "github_issue.created")) is not None
    # the chip: live state from the cache
    tr = (
        team["vic"]
        .get("/api/projects/lab/github/tracked", params={"type": "issue", "id": issue.id})
        .json()
    )
    assert tr["items"][0]["found"] and tr["items"][0]["state"] == "open"
    assert tr["items"][0]["title"] == "Mask bug"
    fake.issues["example-lab/snow-model"][0]["state"] = "closed"
    c.post("/api/projects/lab/repos/example-lab/snow-model/sync")
    db.rollback()
    tr = (
        team["vic"]
        .get("/api/projects/lab/github/tracked", params={"type": "issue", "id": issue.id})
        .json()
    )
    assert tr["items"][0]["state"] == "closed"
    # the item lists the Cairn issue that tracks it
    item = team["vic"].get("/api/projects/lab/repos/example-lab/snow-model/items/5").json()
    assert [e["id"] for e in item["tracked_by"]] == [issue.id]
    # resolver: github_issue key
    info = entities.resolve(db, team["p"], "github_issue", "example-lab/snow-model#5")
    assert info is not None and info.status == "closed" and info.url.endswith("?item=5")


def test_create_github_issue_permissions_and_errors(team, fake, db, actor_for) -> None:
    _connect(team["lena"])
    issue = _cairn_issue(db, team["p"], team["users"]["lena"], actor_for)
    payload = {
        "repo": "example-lab/snow-model",
        "title": "T",
        "link_to": {"type": "issue", "id": issue.id},
    }
    team["vic"].put("/api/me/github", json={"token": GOOD})
    for who in ("cid", "vic"):
        assert team[who].post("/api/projects/lab/github/issues", json=payload).status_code == 403
    assert team["gus"].post("/api/projects/lab/github/issues", json=payload).status_code in (
        403,
        404,
    )
    assert team["out"].post("/api/projects/lab/github/issues", json=payload).status_code == 404
    team["lena"].put("/api/me/github", json={"token": GOOD})
    r = team["lena"].post(
        "/api/projects/lab/github/issues", json={**payload, "repo": "x/not-connected"}
    )
    assert r.status_code == 404
    r = team["lena"].post(
        "/api/projects/lab/github/issues",
        json={**payload, "link_to": {"type": "issue", "id": "nope"}},
    )
    assert r.status_code == 404
    r = team["lena"].post(
        "/api/projects/lab/github/issues", json={**payload, "link_to": {"type": "repo", "id": "x"}}
    )
    assert r.status_code == 422
    # GitHub down: nothing linked
    fake.down = True
    r = team["lena"].post("/api/projects/lab/github/issues", json=payload)
    assert r.status_code == 502
    assert db.scalar(select(Link).where(Link.rel == "tracks")) is None
    # GitHub revoked the token
    fake.down = False
    del fake.users[GOOD]
    r = team["lena"].post("/api/projects/lab/github/issues", json=payload)
    assert r.status_code == 400 and "your token" in r.json()["detail"]


def test_agent_creates_issue_with_its_users_token(
    team, fake, db, make_agent_token, client, actor_for
) -> None:
    _connect(team["lena"])
    team["tom"].put("/api/me/github", json={"token": TOM})
    task = Task(
        project_id=team["p"].id,
        number=1,
        title="Write loader",
        body="Loader text",
        **actor_for(team["users"]["tom"]).creator_fields(),
    )
    db.add(task)
    db.commit()
    h = make_agent_token(team["users"]["tom"])
    r = client.post(
        "/api/projects/lab/github/issues",
        headers=h,
        json={
            "repo": "example-lab/snow-model",
            "title": "Loader",
            "body": "From agent",
            "link_to": {"type": "task", "id": "1"},
        },
    )
    assert r.status_code == 201, r.text
    assert fake.created[-1]["token"] == TOM
    assert "http://testserver/p/lab/tasks/1" in fake.created[-1]["body"]
    ev = db.scalar(select(Event).where(Event.kind == "github_issue.created"))
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == team["users"]["tom"].id


# --------------------------------------------------------------------------- import


def test_import_issue_is_idempotent(team, fake, db) -> None:
    _connect(team["tom"])
    url = "/api/projects/lab/repos/example-lab/snow-model/items/1/import"
    r = team["tom"].post(url, json={"as": "issue"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["created"] and out["entity"]["type"] == "issue"
    issue = db.get(Issue, out["entity"]["id"])
    assert (
        issue.title == "Masks are shifted" and issue.kind == "code_bug" and issue.status == "open"
    )
    assert "Imported from GitHub" in issue.body and "example-lab/snow-model#1" in issue.body
    again = team["tom"].post(url, json={"as": "task"})
    assert again.status_code == 200 and again.json()["created"] is False
    assert again.json()["entity"]["id"] == issue.id
    assert db.scalar(select(Task)) is None
    assert len(list(db.scalars(select(Issue)))) == 1
    assert out["item"]["tracked_by"][0]["id"] == issue.id
    assert db.scalar(select(Event).where(Event.kind == "github_issue.imported")) is not None
    # as task, closed GitHub issue -> done task
    r = team["tom"].post(
        "/api/projects/lab/repos/example-lab/snow-model/items/2/import", json={"as": "task"}
    )
    assert r.status_code == 201
    db.rollback()
    task = db.get(Task, r.json()["entity"]["id"])
    assert task.status == "done" and task.title == "Add docs"
    # roles and missing items
    assert team["vic"].post(url, json={"as": "issue"}).status_code == 403
    assert team["cid"].post(url, json={"as": "issue"}).status_code == 403
    r = team["tom"].post(
        "/api/projects/lab/repos/example-lab/snow-model/items/99/import", json={"as": "issue"}
    )
    assert r.status_code == 404


def test_auto_import_by_label(team, fake, db) -> None:
    _connect(team["tom"], auto_import_label="cairn")
    issues = list(db.scalars(select(Issue)))
    assert [i.title for i in issues] == ["Masks are shifted"]
    assert issues[0].created_by_user_id is None  # the system did it
    # next sync: nothing new
    r = team["tom"].post("/api/projects/lab/repos/example-lab/snow-model/sync").json()
    assert r["imported"] == []
    fake.issues["example-lab/snow-model"].insert(
        0, _issue(6, "Labelled later", labels=["Cairn"], updated="2026-11-16T00:00:00Z")
    )
    r = team["tom"].post("/api/projects/lab/repos/example-lab/snow-model/sync").json()
    assert [x["key"] for x in r["imported"]] == ["example-lab/snow-model#6"]


# --------------------------------------------------------------------------- MCP


def test_mcp_tools(team, fake, db, make_agent_token, actor_for) -> None:
    h = make_agent_token(team["users"]["tom"])
    tok = h.token
    assert run_tool("list_repos", tok, project="lab") == {"repos": []}
    _connect(team["tom"])
    repos = run_tool("list_repos", tok, project="lab")["repos"]
    assert repos[0]["repo"] == "example-lab/snow-model" and repos[0]["open_issues"] == 1
    lst = run_tool(
        "list_github_issues", tok, project="lab", repo="example-lab/snow-model", state="all"
    )
    assert lst["total"] == 2 and lst["items"][0]["ref"].startswith("github_issue:")
    prs = run_tool(
        "list_github_issues",
        tok,
        project="lab",
        repo="example-lab/snow-model",
        kind="pr",
        state="all",
    )
    assert {i["number"] for i in prs["items"]} == {3, 4}
    one = run_tool("get_github_issue", tok, project="lab", ref="gh:example-lab/snow-model#1")
    assert one["body"] == "The mask is off by one."
    with pytest.raises(CairnToolError):
        run_tool("get_github_issue", tok, project="lab", ref="example-lab/snow-model#99")
    imp = run_tool(
        "import_github_issue", tok, project="lab", ref="example-lab/snow-model#1", as_type="task"
    )
    assert imp["created"] and imp["entity"]["type"] == "task"
    again = run_tool("import_github_issue", tok, project="lab", ref="example-lab/snow-model#1")
    assert again["created"] is False and again["entity"]["id"] == imp["entity"]["id"]
    # final round (A10): an agent writes a draft task unless the repo lets agents post
    draft = run_tool(
        "create_github_issue", tok, project="lab", repo="example-lab/snow-model", title="X"
    )
    assert draft["created"] is False and draft["draft"]["type"] == "task"
    assert "Post on GitHub: X" in draft["draft"]["title"]
    from cairn.models import Repo

    db.rollback()
    repo_row = db.scalar(select(Repo).where(Repo.name == "snow-model"))
    repo_row.settings = {**(repo_row.settings or {}), "agents_may_post": True}
    db.commit()
    # create needs the person's token
    with pytest.raises(CairnToolError, match="Account settings"):
        run_tool(
            "create_github_issue", tok, project="lab", repo="example-lab/snow-model", title="X"
        )
    team["tom"].put("/api/me/github", json={"token": TOM})
    made = run_tool(
        "create_github_issue",
        tok,
        project="lab",
        repo="example-lab/snow-model",
        title="From agent",
        body="Body",
        link_to=f"task:{imp['entity']['ref'].split(':')[1]}",
    )
    assert made["created"] and made["linked"]["ref"].startswith("task:")
    assert fake.created[-1]["token"] == TOM and "/p/lab/tasks/" in fake.created[-1]["body"]
    with pytest.raises(CairnToolError):
        run_tool(
            "create_github_issue",
            tok,
            project="lab",
            repo="example-lab/snow-model",
            title="X",
            link_to="nonsense",
        )
    step = Step(
        project_id=team["p"].id,
        title="Fix",
        git_commit=SHA1,
        status="done",
        **actor_for(team["users"]["tom"]).creator_fields(),
    )
    db.add(step)
    db.commit()
    commits = run_tool("list_commits", tok, project="lab", repo="example-lab/snow-model")
    assert (
        commits["commits"][0]["sha"] == SHA1 and commits["commits"][0]["steps"][0]["title"] == "Fix"
    )
    s = run_tool("sync_repo", tok, project="lab", repo="example-lab/snow-model")
    assert s["ok"] and s["repo"] == "example-lab/snow-model"
    # a viewer's agent can read, not sync or create
    vh = make_agent_token(team["users"]["vic"], agent_name="vic-agent")
    assert run_tool("list_repos", vh.token, project="lab")["repos"]
    with pytest.raises(CairnToolError):
        run_tool("sync_repo", vh.token, project="lab", repo="example-lab/snow-model")
    with pytest.raises(CairnToolError):
        run_tool("import_github_issue", vh.token, project="lab", ref="example-lab/snow-model#2")
    oh = make_agent_token(team["users"]["out"], agent_name="out-agent")
    with pytest.raises(CairnToolError):
        run_tool("list_repos", oh.token, project="lab")


# --------------------------------------------------------------------------- vault serializer


def test_vault_round_trip(team, fake, db, make_agent_token) -> None:
    from cairn.models import Agent
    from cairn.vault import registry, serializers_k  # noqa: F401  (registers "repo")

    _connect(team["tom"], auto_import_label="cairn")
    repo = db.scalar(select(Repo))
    s = registry.get_serializer("repo")
    assert s is not None and s.model is Repo and s.folder == "repos"
    assert registry.serializer_for_path("repos/example-lab__snow-model.md") is s
    assert s.path_for(repo) == "repos/example-lab__snow-model.md"
    from cairn.vault import engine

    fm, body = s.to_file(db, repo)
    assert list(fm)[0] == "title" and list(fm)[-1] == "id" and "cairn_type" not in fm
    assert fm["title"] == "example-lab/snow-model" and fm["connected_by"] == "tom"
    full = engine.assemble(db, s, repo, fm)  # the engine adds `created` (a date) and `by`
    assert fm["auto_import_label"] == "cairn" and full["by"] == "tom"
    assert body == "The model code.\n"
    assert s.to_file(db, repo) == (fm, body)  # deterministic
    values = s.from_file(db, team["p"], fm, body)
    for col, val in values.items():
        assert getattr(repo, col) == val, col
    # agent creator and a hand-made file
    h = make_agent_token(team["users"]["lena"])
    agent = db.get(Agent, h.agent_id)
    repo.created_by_user_id, repo.created_by_agent_id = team["users"]["lena"].id, agent.id
    fm, body = s.to_file(db, repo)
    full = engine.assemble(db, s, repo, fm)
    assert (full["by"], full["via"]) == ("lena", "claude-code")
    from cairn.vault import context as vctx

    assert vctx.parse_by_via(db, team["p"].id, full["by"], full["via"]) == (
        team["users"]["lena"].id,
        agent.id,
    )
    v = s.from_file(db, team["p"], {}, "# someone/thing\n\nWhy text\n")
    assert (v["owner"], v["name"], v["why"], v["default_branch"]) == (
        "someone",
        "thing",
        "Why text",
        "main",
    )
    with pytest.raises(ValueError):
        s.from_file(db, team["p"], {"title": "not valid"}, "")


# --------------------------------------------------------------------------- scheduler


def test_scheduler_is_off_in_tests_and_sync_all_works(team, fake, settings, db) -> None:
    assert gh.sync_enabled(settings) is False
    _connect(team["tom"], sync=False)
    assert db.scalar(select(GhItem)) is None

    async def run() -> int:
        async with gh.scheduler(settings) as task:
            assert task is None
        return await gh.sync_all_once()

    assert asyncio.run(run()) == 1
    db.rollback()
    assert len(list(db.scalars(select(GhItem)))) == 4
    assert db.scalar(select(Repo)).last_synced_at is not None


def test_wikilink_lookup_of_github_issue_key(team, fake) -> None:
    """[[gh:owner/name#12]]: the Markdown renderer asks /entities/github_issue/<encoded key>."""
    _connect(team["tom"])
    # the GitHub router's own lookup works today
    r = team["vic"].get("/api/projects/lab/github/item", params={"key": "Example-Lab/snow-model#1"})
    assert r.status_code == 200 and r.json()["state"] == "open"
    assert (
        team["vic"].get("/api/projects/lab/github/item", params={"key": "x/y#1"}).status_code == 404
    )
    r = team["vic"].get(
        "/api/projects/lab/entities/gh/example-lab%2Fsnow-model%231", params={"soft": "true"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["found"] is not False and body["status"] == "open"
    assert body["url"] == "/p/lab/repos/example-lab/snow-model?item=1"


# --------------------------------------------------------------------------- audit round 1


def test_editor_cannot_point_a_repo_file_at_another_repo_with_the_owners_token(team, fake) -> None:
    lena, tom, vic = team["lena"], team["tom"], team["vic"]
    lena.put("/api/me/github", json={"token": GOOD})
    _connect(lena)
    path = "repos/example-lab__snow-model.md"
    cur = tom.get("/api/projects/lab/files/raw", params={"path": path}).json()
    text = cur["content"].replace(
        "title: example-lab/snow-model", "title: example-lab/secret-model"
    )
    assert text != cur["content"]
    r = tom.put(
        "/api/projects/lab/files/raw",
        json={"path": path, "content": text, "base_sha": cur["sha256"]},
    )
    assert r.status_code == 200, r.text
    fake.requests.clear()
    tom.post("/api/projects/lab/repos/example-lab/secret-model/sync")
    sent = [r.headers.get("authorization", "") for r in fake.requests]
    assert not any(GOOD in h for h in sent)
    r = vic.get("/api/projects/lab/repos/example-lab/secret-model/items")
    assert "Secret bug" not in r.text
    # a new hand-made repo file cannot name the owner as the token holder either
    new = "---\ntitle: example-lab/snow-model\nconnected_by: lena\n---\nCode.\n"
    r = tom.put(
        "/api/projects/lab/files/raw",
        json={"path": "repos/example-lab__snow-model-2.md", "content": new},
    )
    assert r.status_code == 200, r.text
    lst = {x["key"]: x for x in lena.get("/api/projects/lab/repos").json()}
    assert lst["example-lab/snow-model"]["reads_with_token"] is False


def test_connect_private_repo_without_token_and_without_sync(team, fake) -> None:
    tom = team["tom"]
    r = tom.post(
        "/api/projects/lab/repos", json={"repo": "example-lab/secret-model", "sync": False}
    )
    assert r.status_code == 201, r.text
    assert "Not checked" in r.json()["error"] and r.json()["ok"] is False
    lst = {x["key"]: x for x in tom.get("/api/projects/lab/repos").json()}
    assert "Not checked" in lst["example-lab/secret-model"]["last_error"]
    # with sync, a repo GitHub cannot find is still refused
    r = tom.post("/api/projects/lab/repos", json={"repo": "example-lab/nothing"})
    assert r.status_code == 404
    # after a token is added, Sync now fills it in
    tom.put("/api/me/github", json={"token": TOM})
    r = tom.post("/api/projects/lab/repos/example-lab/secret-model/sync")
    assert r.status_code == 200, r.text


def test_github_draft_does_not_mention_people(team, fake, db, actor_for) -> None:
    _connect(team["lena"])
    issue = _cairn_issue(db, team["p"], team["users"]["lena"], actor_for)
    issue.body = (
        "@Lena Example can you check the spring months? See [[issue:1]] and "
        "[[0001-mask-bug|the mask bug]]. Mail lena@example.org. Code: `@keep`"
    )
    db.commit()
    d = (
        team["tom"]
        .get("/api/projects/lab/github/draft", params={"type": "issue", "id": issue.id})
        .json()
    )
    body = d["body"]
    assert "@Lena" not in body and "Lena Example can you check" in body
    assert "[[" not in body and "the mask bug" in body and "Mask bug" in body
    assert "lena@example.org" in body and "`@keep`" in body
