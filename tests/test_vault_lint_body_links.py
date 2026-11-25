"""`cairn vault lint` reports broken [[links]] in Markdown bodies (doc text, a step's "how", free
notes), not only in the front matter, and never changes a file. Links that do point somewhere
(an item by type and key, a doc title, a file of the folder, a heading of a note) and links
inside code are not reported."""

from __future__ import annotations

from sqlalchemy import select
from typer.testing import CliRunner

from cairn.cli import app
from cairn.models.core import Project
from cairn.vault import engine, reader


def _lab(db, client, make_user, make_project, login):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    login(client, ann)
    return db.scalar(select(Project).where(Project.slug == "lab"))


def test_lint_reports_broken_body_links(db, client, make_user, make_project, login) -> None:
    project = _lab(db, client, make_user, make_project, login)
    r = client.post(
        "/api/projects/lab/docs", json={"title": "Plan", "body": "See [[issue:999]] first."}
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/projects/lab/steps",
        json={"title": "Train", "why": "w", "how": "Like [[run:no-such-run]] but longer."},
    )
    assert r.status_code == 201, r.text
    pdir = engine.project_dir("lab")
    (pdir / "notes").mkdir(exist_ok=True)
    note = pdir / "notes" / "scratch.md"
    note.write_text("# Scratch\n\nSee [[no-such-note-xyz]] and [[issue:999|the bug]].\n")
    before = {p: p.read_bytes() for p in pdir.rglob("*.md")}
    db.commit()  # end the read snapshot taken before the writes above
    probs = {p["path"]: p["error"] for p in reader.lint_project(db, project)}
    doc_path = next(p for p in probs if p.startswith("docs/"))
    assert "[[issue:999]]" in probs[doc_path], probs
    step_path = next(p for p in probs if p.startswith("steps/"))
    assert "[[run:no-such-run]]" in probs[step_path], probs
    assert "[[no-such-note-xyz]]" in probs["notes/scratch.md"], probs
    assert "[[issue:999]]" in probs["notes/scratch.md"], probs
    # nothing changed
    assert {p: p.read_bytes() for p in pdir.rglob("*.md")} == before

    # the CLI prints them and fails
    out = CliRunner().invoke(app, ["vault", "lint", "-p", "lab"])
    assert out.exit_code == 1, out.output
    assert "[[issue:999]]" in out.output and "notes/scratch.md" in out.output, out.output
    assert "No problems found" not in out.output


def test_lint_keeps_quiet_about_links_that_resolve(
    db, client, make_user, make_project, login
) -> None:
    project = _lab(db, client, make_user, make_project, login)
    issue = client.post("/api/projects/lab/issues", json={"title": "Leak", "kind": "data_bug"})
    assert issue.status_code == 201, issue.text
    n = issue.json()["number"]
    assert (
        client.post("/api/projects/lab/docs", json={"title": "Plan", "body": "x"}).status_code
        == 201
    )
    body = (
        f"See [[issue:{n}]], [[issue:#{n}|the leak]] and [[Plan]] and [[plan]].\n\n"
        "Notes: [[other-note]], [[notes/other-note]], [[other-note#Heading]], [[#Local]],\n"
        "a figure ![[figure.png]].\n\n"
        "`[[issue:999]]` in code is fine.\n\n```\n[[no-such-thing]]\n```\n"
    )
    r = client.post("/api/projects/lab/docs", json={"title": "Good links", "body": body})
    assert r.status_code == 201, r.text
    pdir = engine.project_dir("lab")
    (pdir / "notes").mkdir(exist_ok=True)
    (pdir / "notes" / "other-note.md").write_text("# Other\n\nBack to [[Good links]].\n")
    (pdir / "attachments").mkdir(exist_ok=True)
    (pdir / "attachments" / "figure.png").write_bytes(b"\x89PNG")
    db.commit()  # end the read snapshot taken before the writes above
    assert reader.lint_project(db, project) == []
