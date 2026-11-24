"""Connections round, gate: the demo (with explicit stances, an ignored loose end and the
person's own .obsidian/graph.json) rebuilt from its project folder loses nothing: every link
with its stance, the For and against lines, the suspect items, the loose ends and their ignore
list. The person's graph.json is never overwritten, at rebuild or export."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from cairn import demo, for_against, loose_ends, suspect
from cairn.config import Settings
from cairn.connections import connections
from cairn.models import Finding, Project
from cairn.models.core import Link, User
from cairn.models.ideas import Idea
from cairn.vault import engine, reader
from cairn.vault.obsidian_graph import GRAPH_JSON


def _state(db, project: Project) -> dict[str, Any]:  # noqa: ANN001
    pid = project.id
    links = sorted(
        (lk.src_type, lk.src_id, lk.rel, lk.dst_type, lk.dst_id, lk.note or "", lk.stance)
        for lk in db.scalars(select(Link).where(Link.project_id == pid))
    )
    ideas = list(db.scalars(select(Idea).where(Idea.project_id == pid)))
    results = list(db.scalars(select(Finding).where(Finding.project_id == pid)))
    refs = [("idea", i.id) for i in ideas] + [("finding", f.id) for f in results]
    fa = {k: (v.line, dict(v.refs)) for k, v in for_against.summaries(db, project, refs).items()}
    le = loose_ends.loose_ends(db, project, include_ignored=True)
    return {
        "links": links,
        "for_against": fa,
        "suspect": suspect.suspect_refs(db, project),
        "loose_ends": sorted((i.rule, i.ref) for i in le.items),
        "ignored": sorted(loose_ends.ignored_set(project)),
        "idea_health": {
            i.id: connections(db, project, "idea", i, "for_against")["health"] for i in ideas
        },
    }


def test_demo_connections_survive_a_rebuild(settings: Settings, client, db, login) -> None:  # noqa: ANN001
    demo.seed(settings)
    db.expire_all()
    project = db.scalar(select(Project).where(Project.slug == demo.DEMO_SLUG))
    pid, slug = project.id, project.slug
    lena = db.scalar(select(User).where(User.email == "lena@example.org"))
    login(client, lena, "demo-password")

    # explicit stances of all three kinds (the demo already sets one "informs")
    tests_links = list(
        db.scalars(
            select(Link).where(
                Link.project_id == pid,
                Link.rel == "evidence",
                Link.src_type == "finding",
                Link.dst_type == "idea",
                Link.stance.is_(None),
            )
        )
    )
    assert len(tests_links) >= 2
    for link, stance in zip(tests_links[:2], ("opposes", "supports"), strict=True):
        r = client.patch(f"/api/projects/{slug}/links/{link.id}", json={"stance": stance})
        assert r.status_code == 200, r.text
    # an ignored loose end (team-wide, kept in project.md)
    items = client.get(f"/api/projects/{slug}/loose-ends").json()["items"]
    assert items
    r = client.post(
        f"/api/projects/{slug}/loose-ends/ignore",
        json={"rule": items[0]["rule"], "ref": items[0]["ref"]},
    )
    assert r.status_code == 200, r.text

    pdir = engine.project_dir(slug)
    gj = pdir / GRAPH_JSON
    assert gj.exists()  # the demo folder got the default colour groups
    gj.write_text('{"mine": true}\n')  # the person's own graph settings

    db.rollback()  # end the old read snapshot: see what the server committed
    project = db.get(Project, pid)
    before = _state(db, project)
    stances = {s for *_x, s in before["links"] if s}
    assert stances == {"supports", "opposes", "informs"}
    assert before["ignored"] and before["suspect"]
    assert any("contradict" in line for line, _r in before["for_against"].values())

    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, pdir)
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]
    after = _state(db, db.get(Project, pid))
    for key in before:
        assert after[key] == before[key], key
    # never overwritten, at rebuild or export
    assert json.loads(gj.read_text()) == {"mine": True}
    reader.export_project(db, db.get(Project, pid))
    db.commit()
    assert json.loads(gj.read_text()) == {"mine": True}
