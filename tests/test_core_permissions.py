"""Permissions matrix: who can read and write a private and a public project."""

import pytest

READ = "/api/projects/{slug}/events"


def _write(c, slug, headers=None):
    return c.patch(f"/api/projects/{slug}", json={"description": "changed"}, headers=headers or {})


@pytest.fixture
def world(make_user, make_project, add_member, make_agent_token, make_user_token):
    owner = make_user("owner@example.org")
    editor = make_user("editor@example.org")
    viewer = make_user("viewer@example.org")
    stranger = make_user("stranger@example.org")
    private = make_project(owner, "private", slug="priv")
    public = make_project(owner, "public", slug="pub")
    for p in (private, public):
        add_member(p, editor, "editor")
        add_member(p, viewer, "viewer")
    return {
        "owner": owner,
        "editor": editor,
        "viewer": viewer,
        "stranger": stranger,
        "editor_agent": make_agent_token(editor),
        "editor_agent_ro": make_agent_token(editor, scopes=["read"], agent_name="reader"),
        "viewer_agent": make_agent_token(viewer),
        "stranger_agent": make_agent_token(stranger),
    }


@pytest.mark.parametrize(
    "who, slug, read, write",
    [
        ("anon", "priv", 404, 404),
        ("anon", "pub", 200, 401),
        ("stranger", "priv", 404, 404),
        ("stranger", "pub", 200, 403),
        ("viewer", "priv", 200, 403),
        ("viewer", "pub", 200, 403),
        ("editor", "priv", 200, 200),
        ("editor", "pub", 200, 200),
        ("owner", "priv", 200, 200),
        ("editor_agent", "priv", 200, 200),
        ("editor_agent_ro", "priv", 200, 403),
        ("viewer_agent", "priv", 200, 403),
        ("stranger_agent", "priv", 404, 404),
        ("stranger_agent", "pub", 200, 403),
    ],
)
def test_matrix(world, new_client, login, who, slug, read, write):
    c = new_client()
    headers = {}
    if who in world and who.endswith(("agent", "_ro")):
        headers = world[who]
    elif who != "anon":
        login(c, world[who])
    assert c.get(READ.format(slug=slug), headers=headers).status_code == read
    assert _write(c, slug, headers).status_code == write


def test_unknown_project_is_404(client):
    assert client.get("/api/projects/nope").status_code == 404


def test_agent_actor_is_recorded(world, new_client):
    c = new_client()
    h = world["editor_agent"]
    assert _write(c, "priv", h).status_code == 200
    ev = c.get("/api/projects/priv/events", headers=h).json()["items"][0]
    assert ev["kind"] == "project.updated"
    assert ev["actor"]["user"]["id"] == world["editor"].id
    assert ev["actor"]["agent"]["name"] == "claude-code"
