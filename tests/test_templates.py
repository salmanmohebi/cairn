"""Module O3: project and doc templates (Markdown files in src/cairn/templates/)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from cairn.api import templates as tmpl
from cairn.enums import STAGES
from cairn.models import Chapter, Doc, Event, Project

DOC_IDS = {
    "meeting-notes",
    "experiment-report",
    "paper-draft",
    "rebuttal",
    "dataset-card",
    "onboarding-guide",
}


def test_template_files_are_valid():
    docs = tmpl.doc_templates()
    assert set(docs) == DOC_IDS
    assert list(docs)[0] == "meeting-notes"  # sorted by "order"
    for t in docs.values():
        assert t.kind in tmpl.DOC_KINDS and t.title and t.description and t.body.strip()
    projects = tmpl.project_templates()
    assert list(projects) == ["empty", "ml-research"]
    ml = projects["ml-research"]
    assert [c.stage for c in ml.chapters] == [s for s in STAGES if s != "other"]
    assert set(ml.docs) <= DOC_IDS
    assert "{project}" in ml.start_here
    assert projects["empty"].chapters == () and projects["empty"].start_here == ""


def test_doc_template_api(anon_client):
    r = anon_client.get("/api/templates/docs")
    assert r.status_code == 200
    items = r.json()
    assert {t["id"] for t in items} == DOC_IDS
    assert all(t["body"] is None for t in items)  # the list has no bodies
    t = anon_client.get("/api/templates/docs/meeting-notes").json()
    today = date.today().isoformat()
    assert t["doc_title"] == f"Meeting notes {today}" and t["kind"] == "note"
    assert t["body"].startswith(f"# Meeting notes {today}") and "## Action items" in t["body"]
    assert anon_client.get("/api/templates/docs/nope").status_code == 404
    assert anon_client.get("/api/templates/docs/..%2Fsecret").status_code == 404


def test_project_template_api(anon_client):
    items = anon_client.get("/api/templates/projects").json()
    assert [t["id"] for t in items] == ["empty", "ml-research"]
    ml = items[1]
    assert len(ml["chapters"]) == 9 and ml["chapters"][0]["stage"] == "data"
    assert [d["id"] for d in ml["docs"]] == ["onboarding-guide", "experiment-report", "paper-draft"]
    assert ml["start_here"] is None
    full = anon_client.get("/api/templates/projects/ml-research").json()
    assert full["start_here"].startswith("# Start here")


@pytest.fixture
def team(make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="lab", name="Snow lab")
    add_member(p, vic, "viewer")
    return {"ana": ana, "vic": vic, "out": out, "p": p}


def test_apply_ml_research(client, login, team, db):
    login(client, team["ana"])
    r = client.post("/api/templates/projects/ml-research/apply", json={"project": "lab"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["start_here"] is True and len(out["chapters"]) == 9 and len(out["docs"]) == 3
    assert out["chapters"][0]["url"] == "/p/lab/story?chapter=1"
    db.rollback()
    db.expire_all()
    project = db.scalar(select(Project).where(Project.slug == "lab"))
    assert project.start_here.startswith("# Start here\n\n**Snow lab**")
    chapters = list(db.scalars(select(Chapter).order_by(Chapter.number)))
    assert [(c.number, c.stage, c.status) for c in chapters][:2] == [
        (1, "data", "planned"),
        (2, "design", "planned"),
    ]
    assert [c.position for c in chapters] == [float(i) for i in range(1, 10)]
    docs = {d.title: d for d in db.scalars(select(Doc))}
    assert set(docs) == {"Onboarding guide", "Experiment report", "Paper draft"}
    assert docs["Paper draft"].kind == "paper"
    kinds = [e.kind for e in db.scalars(select(Event).order_by(Event.seq))]
    assert kinds.count("chapter.created") == 9 and kinds.count("doc.created") == 3
    assert "project.updated" in kinds

    # applying again changes nothing
    again = client.post("/api/templates/projects/ml-research/apply", json={"project": "lab"})
    out = again.json()
    assert out["start_here"] is False and out["chapters"] == [] and out["docs"] == []
    assert len(out["skipped"]) == 1 + 9 + 3
    hits = client.get("/api/projects/lab/search", params={"q": "rebuttal"}).json()["items"]
    assert any(h["type"] == "chapter" for h in hits)


def test_apply_keeps_existing_start_here(client, login, team, db):
    team["p"].start_here = "Our own text."
    db.commit()
    login(client, team["ana"])
    r = client.post("/api/templates/projects/ml-research/apply", json={"project": "lab"})
    assert r.json()["start_here"] is False
    db.rollback()
    db.expire_all()
    assert db.get(Project, team["p"].id).start_here == "Our own text."
    r = client.post("/api/templates/projects/empty/apply", json={"project": "lab"})
    assert r.status_code == 200 and r.json()["chapters"] == []


def test_apply_permissions(client, login, team, new_client, anon_client, make_agent_token):
    url = "/api/templates/projects/ml-research/apply"
    viewer = login(new_client(), team["vic"])
    assert viewer.post(url, json={"project": "lab"}).status_code == 403
    outsider = login(new_client(), team["out"])
    assert outsider.post(url, json={"project": "lab"}).status_code == 404
    assert anon_client.post(url, json={"project": "lab"}).status_code == 404
    assert (
        client.post("/api/templates/projects/nope/apply", json={"project": "lab"}).status_code
        == 404
    )
    tok = make_agent_token(team["ana"])
    r = anon_client.post(url, json={"project": "lab"}, headers=tok)
    assert r.status_code == 200 and len(r.json()["chapters"]) == 9
    ro = make_agent_token(team["ana"], scopes=("read",), agent_name="reader")
    assert anon_client.post(url, json={"project": "lab"}, headers=ro).status_code == 403


def test_fill():
    assert tmpl.fill("{date} {project}", project="X", today=date(2026, 1, 2)) == "2026-01-02 X"
    assert tmpl.fill("{project} {other}") == "This project {other}"
