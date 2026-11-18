"""v2 foundation: role ladder, sections, can(), new entity types, vault registry, MCP modules."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from cairn import entities
from cairn.enums import ENTITY_TYPES, RELS, ROLE_RANK, ROLES, SECTIONS
from cairn.links import add_link
from cairn.models import Chapter, GhItem, Idea, Membership, Repo, VaultFile
from cairn.permissions import (
    COMMENT_ROLE,
    KNOWN_SECTIONS,
    PROJECT_WIDE,
    can,
    project_dep,
    require_project_role,
    section_for_entity,
)
from cairn.vault import registry


@pytest.fixture
def team(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    cid = make_user("cid@example.org", "Cid")
    vic = make_user("vic@example.org", "Vic")
    gus = make_user("gus@example.org", "Gus")
    p = make_project(ana, "private", slug="lab")
    add_member(p, cid, "commenter")
    add_member(p, vic, "viewer")
    add_member(p, gus, "guest")
    idea = Idea(
        project_id=p.id, number=1, title="Try snow masks", **actor_for(ana).creator_fields()
    )
    db.add(idea)
    db.commit()
    return {"ana": ana, "cid": cid, "vic": vic, "gus": gus, "p": p, "idea": idea}


def test_role_ladder_and_enums() -> None:
    assert set(ROLES) == {"owner", "editor", "commenter", "viewer", "guest"}
    assert ROLE_RANK["guest"] == ROLE_RANK["viewer"] < ROLE_RANK["commenter"]
    assert ROLE_RANK["commenter"] < ROLE_RANK["editor"] < ROLE_RANK["owner"]
    assert {"part_of", "tracks"} <= set(RELS)
    assert {"chapter", "repo", "github_issue", "submission", "review_point", "file"} <= set(
        ENTITY_TYPES
    )
    assert "share" not in ENTITY_TYPES
    assert set(entities.REGISTRY) == set(ENTITY_TYPES)
    assert "story" in SECTIONS and PROJECT_WIDE in KNOWN_SECTIONS
    assert COMMENT_ROLE == "viewer"  # v1: every member may comment


def test_sections() -> None:
    assert section_for_entity("finding") == "results"
    assert section_for_entity("github_issue") == "repos"
    assert section_for_entity("review_point") == "submissions"
    assert section_for_entity(None) == PROJECT_WIDE
    assert project_dep("viewer", "ideas") is project_dep("viewer", "ideas")
    with pytest.raises(ValueError):
        project_dep("viewer", "nope")


def test_require_project_role_with_section(db, team, actor_for) -> None:
    ana, cid = actor_for(team["ana"]), actor_for(team["cid"])
    assert require_project_role(db, "lab", ana, "editor", section="ideas").id == team["p"].id
    assert require_project_role(db, "lab", cid, "commenter", section="ideas").id == team["p"].id
    with pytest.raises(HTTPException) as e:
        require_project_role(db, "lab", cid, "editor", section="ideas")
    assert e.value.status_code == 403
    with pytest.raises(ValueError):
        require_project_role(db, "lab", ana, "viewer", section="nope")


def test_can(db, team, actor_for) -> None:
    p = team["p"]
    assert can(actor_for(team["ana"]), p, "manage", "project")
    assert can(actor_for(team["cid"]), p, "comment", "ideas")
    assert not can(actor_for(team["cid"]), p, "write", ("idea", team["idea"].id))
    assert can(actor_for(team["vic"]), p, "read", "doc:abc")
    assert not can(actor_for(team["vic"]), p, "write", "ideas")
    # module L: a guest sees only the sections in Membership.scopes (none here)
    assert not can(actor_for(team["gus"]), p, "read", "results")


def test_commenter_votes_and_adds_notes_but_cannot_edit(
    client, new_client, login, team, db
) -> None:
    login(client, team["ana"])
    board = client.post("/api/projects/lab/boards", json={"title": "Masks"}).json()
    cid = login(new_client(), team["cid"])
    vic = login(new_client(), team["vic"])
    # commenter: vote on ideas, add notes, comment; no edits
    assert cid.post("/api/projects/lab/ideas/1/vote", json={"value": 1}).status_code == 200
    assert cid.post("/api/projects/lab/ideas", json={"title": "x"}).status_code == 403
    r = cid.post(f"/api/projects/lab/boards/{board['id']}/notes", json={"text": "Mine"})
    assert r.status_code == 201, r.text
    mine = r.json()
    r = cid.patch(f"/api/projects/lab/boards/{board['id']}/notes/{mine['id']}", json={"x": 5})
    assert r.status_code == 200, r.text
    other = client.post(f"/api/projects/lab/boards/{board['id']}/notes", json={"text": "Ana's"})
    r = cid.patch(
        f"/api/projects/lab/boards/{board['id']}/notes/{other.json()['id']}", json={"x": 5}
    )
    assert r.status_code == 403
    r = cid.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": team["idea"].id, "body": "Nice"},
    )
    assert r.status_code == 201, r.text
    # viewer: still no idea votes or notes (v1), but may comment (v1)
    assert vic.post("/api/projects/lab/ideas/1/vote", json={"value": 1}).status_code == 403
    assert (
        vic.post(f"/api/projects/lab/boards/{board['id']}/notes", json={"text": "x"}).status_code
        == 403
    )


def test_new_columns_have_defaults(db, team) -> None:
    m = db.scalar(select(Membership).where(Membership.user_id == team["gus"].id))
    assert m.scopes == [] and m.prefs == {}
    assert team["p"].settings == {} and team["p"].vault_remote is None


def test_v2_entity_lookups(db, team, actor_for) -> None:
    p = team["p"]
    ana = actor_for(team["ana"])
    repo = Repo(project_id=p.id, owner="Example", name="snow-model", **ana.creator_fields())
    db.add(repo)
    db.flush()
    item = GhItem(project_id=p.id, repo_id=repo.id, number=12, title="Fix masks", state="open")
    ch = Chapter(project_id=p.id, number=1, title="Masks", stage="data")
    vf = VaultFile(project_id=p.id, path="notes/plan.md", sha256="0" * 64)
    db.add_all([item, ch, vf])
    db.commit()
    got = entities.get_entity(db, p.id, "repo", "example/SNOW-model")
    assert got is not None and got.id == repo.id
    info = entities.resolve(db, p, "github_issue", "Example/snow-model#12")
    assert info is not None and info.title == "Example/snow-model#12 Fix masks"
    assert info.url == "/p/lab/repos/Example/snow-model?item=12"
    assert entities.resolve(db, p, "file", "notes/plan.md").url == "/p/lab/files/notes/plan.md"
    assert entities.resolve(db, p, "chapter", "1").title == "Masks"
    many = entities.resolve_many(db, p, [("github_issue", "Example/snow-model#12")])
    assert ("github_issue", "Example/snow-model#12") in many
    link = add_link(db, p.id, ana, ("idea", team["idea"].id), "part_of", ("chapter", ch.id))
    assert link.rel == "part_of"


def test_vault_registry() -> None:
    class Dummy:
        pass

    def path_for(obj) -> str:
        return f"zz-test/{obj}.md"

    s = registry.register_serializer(
        "chapter_test",
        "zz-test/sub",
        path_for,
        lambda db, obj: ({"id": obj}, "body"),
        lambda db, project, fm, body: {"title": fm["id"]},
        model=Dummy,
    )
    try:
        assert registry.get_serializer("chapter_test") is s
        assert registry.serializer_for_model(Dummy) is s
        assert registry.serializer_for_path("zz-test/sub/a.md") is s
        assert registry.serializer_for_path("zz-test/a.md") is None
        with pytest.raises(ValueError):
            registry.register_serializer("x", "../up", path_for, s.to_file, s.from_file)
    finally:
        registry.unregister("chapter_test")
    assert registry.serializer_for_model(Dummy) is None
    registry.load_serializers()  # every module imports


def test_v2_mcp_modules_load(app) -> None:
    from cairn import mcp_tools

    for name in mcp_tools.MODULES:
        assert callable(__import__(name, fromlist=["register"]).register)
