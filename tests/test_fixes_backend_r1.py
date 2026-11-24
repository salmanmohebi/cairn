"""Regression tests for the backend fixes of the final review, round 1: board canvases that a
person edits, hand-made files with only a title, CRLF/BOM files, comment sidecar names, result
status rules, status ranking and warnings, generated decks, meeting action items, tokens from the
Connect page, and assignees who are commenters."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from cairn.models import Project
from cairn.vault import engine, reader
from cairn.vault.fmt import parse_file


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    nina = make_user("nina@example.org", "Nina Roth")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    add_member(p, nina, "commenter")
    return {
        "p": p,
        "lena_user": lena,
        "tom_user": tom,
        "nina_user": nina,
        "lena": login(new_client(), lena),
        "tom": login(new_client(), tom),
        "nina": login(new_client(), nina),
        "dir": engine.project_dir("lab"),
        "db": db,
    }


@pytest.fixture
def quiet():  # noqa: ANN201
    from cairn.vault import watcher

    watcher.reset()
    engine.reset_quiet()
    yield watcher
    watcher.reset()
    engine.reset_quiet()


def _ingest(lab, *paths: str) -> None:  # noqa: ANN001
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    for path in paths:
        reader.ingest_path(db, project, path)
    db.commit()
    db.expire_all()


def _problems(lab) -> list[dict]:  # noqa: ANN001
    db = lab["db"]
    db.rollback()
    return reader.problems_of(db, db.get(Project, lab["p"].id))


# --------------------------------------------------------------------------- board canvas


def test_hand_edit_of_a_canvas_never_gets_front_matter(lab, quiet) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    bid = lena.post("/api/projects/lab/boards", json={"title": "Repro board"}).json()["id"]
    for t in ("One", "Two"):
        lena.post(f"/api/projects/lab/boards/{bid}/notes", json={"text": t})
    canvas = lab["dir"] / "boards" / "repro-board.canvas"
    data = json.loads(canvas.read_text())
    text_nodes = [n for n in data["nodes"] if n["type"] == "text"]
    text_nodes[-1]["x"] = 500
    canvas.write_text(json.dumps(data, indent=2))
    quiet.apply_changes(engine.vault_root(), {str(canvas)}, now=1.0)
    db.rollback()
    # the quiet window passes: nothing may add `id:` on top of the JSON
    engine.flush_deferred(force=True)
    text = canvas.read_text()
    assert not text.startswith("---"), text[:80]
    json.loads(text)
    # the next app change of the board writes the .md and the .canvas, never "*.canvas.canvas"
    detail = lena.get(f"/api/projects/lab/boards/{bid}").json()
    nid = detail["notes"][0]["id"]
    engine.reset_quiet()
    r = lena.patch(f"/api/projects/lab/boards/{bid}/notes/{nid}", json={"text": "Changed"})
    assert r.status_code == 200, r.text
    assert not list((lab["dir"] / "boards").glob("*.canvas.canvas"))
    json.loads(canvas.read_text())
    assert "Changed" in canvas.read_text()
    md = parse_file((lab["dir"] / "boards" / "repro-board.md").read_text())[0]
    assert md["title"] == "Repro board"
    # a rebuild still finds the board
    r = lena.post("/api/projects/lab/vault/rebuild")
    assert r.status_code == 200, r.text
    assert any(b["id"] == bid for b in lena.get("/api/projects/lab/boards").json()["items"])


def test_canvas_with_front_matter_from_older_versions_is_read(lab, quiet) -> None:  # noqa: ANN001
    lena = lab["lena"]
    bid = lena.post("/api/projects/lab/boards", json={"title": "Old board"}).json()["id"]
    lena.post(f"/api/projects/lab/boards/{bid}/notes", json={"text": "Keep me"})
    canvas = lab["dir"] / "boards" / "old-board.canvas"
    canvas.write_text('---\nid: "01M7SB7Y7VXQFCH0Z3RNNXH3EA"\n---\n\n' + canvas.read_text())
    _ingest(lab, "boards/old-board.canvas")
    assert not [p for p in _problems(lab) if p["path"].startswith("boards/")]
    detail = lena.get(f"/api/projects/lab/boards/{bid}").json()
    assert [n["text"] for n in detail["notes"]] == ["Keep me"]
    from cairn.vault.serializers_v1 import canvas_path

    assert canvas_path("boards/x.canvas") == "boards/x.canvas"
    assert canvas_path("boards/x.md") == "boards/x.canvas"


# --------------------------------------------------------------------------- hand-made files


def test_hand_made_dataset_meeting_submission_with_only_a_title(lab) -> None:  # noqa: ANN001
    from cairn.models import Dataset, Meeting
    from cairn.models.submissions import Submission

    d = lab["dir"]
    files = {
        "datasets/my-dataset.md": '---\ntitle: "Hand dataset: station snow depth"\n---\n',
        "meetings/2026-11-18-hand-meeting.md": "---\ntitle: Hand meeting\n---\n\nNotes.\n",
        "meetings/no-date-meeting.md": "---\ntitle: No date\n---\n",
        "submissions/my-submission.md": "---\ntitle: Hand submission\n---\n",
    }
    for rel, text in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
    _ingest(lab, *files)
    assert _problems(lab) == []
    db = lab["db"]
    ds = db.scalar(select(Dataset).where(Dataset.name.like("Hand dataset%")))
    assert ds is not None and ds.slug == "my-dataset"
    m = db.scalar(select(Meeting).where(Meeting.title == "Hand meeting"))
    assert m is not None and str(m.date) == "2026-11-18"
    assert db.scalar(select(Meeting).where(Meeting.title == "No date")).date is not None
    sub = db.scalar(select(Submission).where(Submission.title == "Hand submission"))
    assert sub is not None and sub.slug == "my-submission"


def test_database_errors_are_shown_without_sql() -> None:
    from sqlalchemy.exc import IntegrityError

    exc = IntegrityError(
        "INSERT INTO x", {}, Exception("NOT NULL constraint failed: datasets.slug")
    )
    msg = reader._friendly_error(exc)
    assert "INSERT" not in msg and "slug" in msg


def test_crlf_and_bom_file_keeps_its_style_on_an_app_write(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Windows idea"}).json()
    f = next((lab["dir"] / "ideas").glob("*windows-idea.md"))
    text = f.read_text().replace("\n", "\r\n")
    f.write_bytes(b"\xef\xbb\xbf" + text.encode())
    _ingest(lab, f.relative_to(lab["dir"]).as_posix())
    r = lena.patch(f"/api/projects/lab/ideas/{idea['id']}", json={"status": "planned"})
    assert r.status_code == 200, r.text
    after = f.read_bytes()
    assert after.startswith(b"\xef\xbb\xbf")
    old_lines = (b"\xef\xbb\xbf" + text.encode()).split(b"\r\n")
    new_lines = after.split(b"\r\n")
    assert b"\n" not in after.replace(b"\r\n", b"")
    changed = [a for a, b in zip(old_lines, new_lines, strict=False) if a != b]
    assert len(old_lines) == len(new_lines) and len(changed) == 1, changed
    assert b"planned" in changed[0] or b"status" in changed[0]


def test_doc_with_only_a_heading_keeps_the_heading(lab, quiet) -> None:  # noqa: ANN001
    from cairn.models import Doc

    lena = lab["lena"]
    f = lab["dir"] / "docs" / "my-doc.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("# Hand doc with only a heading\n\nSome text.\n")
    _ingest(lab, "docs/my-doc.md")
    doc = lab["db"].scalar(select(Doc).where(Doc.title == "Hand doc with only a heading"))
    assert doc is not None
    # a later app write of the doc (here a new body) keeps the person's heading
    r = lena.put(
        f"/api/projects/lab/docs/{doc.id}",
        json={"base_version": doc.version, "body": "Some text.\n\nMore."},
    )
    assert r.status_code == 200, r.text
    text = f.read_text()
    fm, body = parse_file(text)
    assert "title" not in fm
    assert body.startswith("# Hand doc with only a heading\n"), body
    assert "More." in body
    # read back: same title, no duplicate heading in the text
    _ingest(lab, "docs/my-doc.md")
    lab["db"].refresh(doc)
    assert doc.title == "Hand doc with only a heading"
    assert not (doc.body or "").startswith("#")
    # a new title in the app changes the heading
    r = lena.put(
        f"/api/projects/lab/docs/{doc.id}",
        json={"base_version": r.json()["version"], "title": "New name"},
    )
    assert r.status_code == 200, r.text
    assert parse_file(f.read_text())[1].startswith("# New name\n")


# --------------------------------------------------------------------------- comment sidecars


def _note_names(pdir) -> list[str]:  # noqa: ANN001
    names = [
        p.stem.lower()
        for p in pdir.rglob("*.md")
        if ".git" not in p.parts and ".cairn" not in p.parts
    ]
    return sorted({n for n in names if names.count(n) > 1})


def test_comment_files_have_their_own_names(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Elevation"}).json()
    doc = lena.post("/api/projects/lab/docs", json={"title": "Evaluation plan"}).json()
    for t, i in (("idea", idea["id"]), ("doc", doc["id"])):
        r = lena.post(
            "/api/projects/lab/comments", json={"target_type": t, "target_id": i, "body": "Hi"}
        )
        assert r.status_code == 201, r.text
    d = lab["dir"]
    side = d / "comments" / "docs" / "evaluation-plan.comments.md"
    assert side.is_file()
    assert not (d / "comments" / "docs" / "evaluation-plan.md").exists()
    assert list((d / "comments" / "ideas").glob("*.comments.md"))
    assert _note_names(d) == []
    # the sidecar's target link names the doc, which Obsidian now finds without doubt
    assert "[[evaluation-plan]]" in side.read_text()


def test_old_comment_file_names_are_read_and_replaced(lab) -> None:  # noqa: ANN001
    from cairn.models import Comment

    lena = lab["lena"]
    doc = lena.post("/api/projects/lab/docs", json={"title": "Data pipeline"}).json()
    lena.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": doc["id"], "body": "First"},
    )
    d = lab["dir"]
    new = d / "comments" / "docs" / "data-pipeline.comments.md"
    old = d / "comments" / "docs" / "data-pipeline.md"
    new.rename(old)  # a folder from an older version
    assert any("comment files" in r for r in reader.needs_migration(d))
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    report = reader.rebuild_project(db, d, project)
    db.commit()
    assert not [p for p in report["problems"] if p["path"].startswith("comments/")], report
    assert [c.body for c in db.scalars(select(Comment))] == ["First"]
    # the next comment writes the new file and removes the old one (no comment twice)
    lena.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": doc["id"], "body": "Second"},
    )
    assert new.is_file() and not old.exists()
    text = new.read_text()
    assert "First" in text and "Second" in text


def test_comment_file_removed_by_hand_removes_its_comments(lab, quiet) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Elevation"}).json()
    for body in ("One", "Two"):
        lena.post(
            "/api/projects/lab/comments",
            json={"target_type": "idea", "target_id": idea["id"], "body": body},
        )
    side = next((lab["dir"] / "comments" / "ideas").glob("*.comments.md"))
    side.unlink()
    quiet.apply_changes(engine.vault_root(), {str(side)}, now=1.0)
    quiet.apply_changes(engine.vault_root(), set(), now=10.0)
    db.rollback()
    got = lena.get(f"/api/projects/lab/ideas/{idea['id']}").json()
    assert got["comment_count"] == 0
    lena.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": idea["id"], "body": "New"},
    )
    text = side.read_text()
    assert "New" in text and "One" not in text and "Two" not in text


def test_two_files_with_the_same_name_get_a_health_note(lab) -> None:  # noqa: ANN001
    d = lab["dir"]
    (d / "datasets").mkdir(parents=True, exist_ok=True)
    (d / "datasets" / "satellite-snow.md").write_text("---\ntitle: Satellite snow\n---\n")
    _ingest(lab, "datasets/satellite-snow.md")
    (d / "docs").mkdir(parents=True, exist_ok=True)
    (d / "docs" / "satellite-snow.md").write_text("---\ntitle: Notes on the maps\n---\n")
    _ingest(lab, "docs/satellite-snow.md")
    probs = {p["path"]: p["error"] for p in _problems(lab)}
    assert "docs/satellite-snow.md" in probs
    assert "same name" in probs["docs/satellite-snow.md"]
    assert "datasets/satellite-snow.md" in probs["docs/satellite-snow.md"]


# --------------------------------------------------------------------------- status and decks

P = "/api/projects/lab"


def test_status_ranks_bias_by_distance_to_zero_and_prefers_rmse() -> None:
    from types import SimpleNamespace

    from cairn import status

    def run(**m):  # noqa: ANN003, ANN202
        return SimpleNamespace(metrics=m)

    assert status.goal_for("tas/bias") == "zero"
    assert status.goal_for("tas/rmse") == "min"
    assert status.goal_for("acc") == "max"
    assert status.goal_for("tas/skill") == "max"
    # bias is the most common and first by name, but RMSE is the better default
    runs = [run(**{"tas/bias": -0.05, "tas/rmse": 1.0, "pr/bias": 0.1}) for _ in range(3)]
    assert status.pick_metric(runs) == "tas/rmse"
    # only bias logged: it is used, closest to 0 wins
    assert status.pick_metric([run(**{"tas/bias": 0.1})]) == "tas/bias"
    vals = [-0.0495, -0.0458, 0.01]
    assert status.best_value(vals, "zero", key=lambda v: v) == 0.01
    assert status.delta_pct(-0.0495, -0.0458, "zero") > 0  # further from 0 = worse


def test_status_best_run_by_bias_is_the_one_closest_to_zero(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    for name, bias in (("baseline", -0.0458), ("main7", -0.0495), ("main8", 0.012)):
        r = c.post(f"{P}/runs", json={"name": name, "group": "a", "metrics": {"tas/bias": bias}})
        assert r.status_code == 201, r.text
    st = c.get(f"{P}/status").json()
    assert st["models"]["metric"] == "tas/bias" and st["models"]["goal"] == "zero"
    g = st["models"]["groups"][0]
    assert g["best"]["title"] == "main8" and g["better"] is True
    r = c.post(f"{P}/status/config", json={"goal": "zero"})
    assert r.status_code in (200, 404, 405), r.text


def _issue_on(c, dataset_id: str, status: str = "confirmed") -> dict:  # noqa: ANN001
    r = c.post(
        f"{P}/issues",
        json={
            "title": "Cloudy pixels",
            "kind": "data_bug",
            "severity": "high",
            "status": status,
            "affects": [{"type": "dataset", "id": dataset_id}],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_status_and_deck_flag_results_and_runs_with_issues(lab) -> None:  # noqa: ANN001
    c, tom = lab["lena"], lab["tom"]
    ds = c.post(f"{P}/datasets", json={"name": "Satellite maps"}).json()
    base = c.post(
        f"{P}/runs", json={"name": "unet-baseline", "group": "unet", "metrics": {"rmse": 0.3}}
    ).json()
    run = c.post(
        f"{P}/runs",
        json={
            "name": "unet-cloudmask",
            "group": "unet",
            "metrics": {"rmse": 0.2},
            "inputs": [f"dataset:{ds['id']}"],
        },
    ).json()
    assert base and run
    # a published result nobody checked, with evidence on the affected data
    f = c.post(
        f"{P}/findings",
        json={"title": "Mask cuts RMSE", "status": "published", "evidence": [f"run:{run['id']}"]},
    ).json()
    issue = _issue_on(c, ds["id"])
    st = c.get(f"{P}/status").json()
    res = next(i for i in st["results"]["items"] if i["id"] == f["id"])
    warns = " ".join(res["extra"]["warnings"])
    assert "open issue" in warns and "Not checked by a teammate" in warns
    best = st["models"]["groups"][0]["best"]
    assert best["title"] == "unet-cloudmask"
    assert best["extra"]["open_issues"] == 1 and best["extra"]["warnings"]
    # the issue is fixed: the run and the result were made before the fix
    r = c.patch(f"{P}/issues/{issue['id']}", json={"status": "fixed"})
    assert r.status_code == 200, r.text
    st = c.get(f"{P}/status").json()
    best = st["models"]["groups"][0]["best"]
    assert best["extra"]["fixed_issues"] == 1
    assert any("Made before a fix" in w for w in best["extra"]["warnings"])
    # the deck says so too
    r = c.post(f"{P}/presentations", json={"title": "Friday", "source": "status"})
    assert r.status_code == 201, r.text
    text = (lab["dir"] / r.json()["path"]).read_text()
    assert "Made before a fix" in text
    assert "Not checked by a teammate" in text
    assert "checked result" not in text.split("## TL;DR", 1)[1].split("---", 1)[0]
    assert tom  # (a teammate exists; the check itself is tested elsewhere)


def test_generated_deck_fits_long_names(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    runs = []
    for k in range(13):
        name = f"stage1-europe-south-main{k}-1km-with-a-long-suffix-{k:02d}"
        if k == 0:
            name = "stage1-europe-south-baseline-1km-with-a-long-suffix"
        r = c.post(
            f"{P}/runs",
            json={
                "name": name,
                "status": "done",
                "group": "stage1 2026-11-12 europe south",
                "metrics": {f"m{j}/rmse": 0.1 * (20 - k + j) for j in range(8)},
            },
        )
        runs.append(r.json())
    f = c.post(
        f"{P}/findings",
        json={
            "title": "Many runs agree",
            "status": "published",
            "evidence": [f"run:{r['id']}" for r in runs[:11]],
        },
    ).json()
    assert f["id"]
    r = c.post(f"{P}/presentations", json={"title": "Big status", "source": "status"})
    assert r.status_code == 201, r.text
    text = (lab["dir"] / r.json()["path"]).read_text()
    fm, body = parse_file(text)
    assert "section.dense" in fm["style"]
    slides = body.split("\n---\n")
    models = next(s for s in slides if "## Models" in s)
    assert "_class: dense" in models
    group = next(s for s in slides if "best run vs the baseline" in s)
    assert "_class: dense" in group
    assert group.count("\n| ") <= 2 + 6  # header + rule + at most 6 metric rows
    result = next(s for s in slides if "## Many runs agree" in s)
    ev = next(ln for ln in result.splitlines() if ln.startswith("Evidence:"))
    assert ev.endswith("and 7 more")
    backups = [s for s in slides if "## Backup: all runs" in s]
    assert len(backups) == 2
    for s in backups:
        assert "_class: dense" in s
        rows = [ln for ln in s.splitlines() if ln.startswith("| ") and "---" not in ln]
        assert len(rows) <= 1 + 9
    # a refresh keeps working with the paged blocks
    r = c.post(f"{P}/presentations/refresh", json={"deck": r.json()["path"], "dry_run": True})
    assert r.status_code == 200, r.text
    states = {b["key"]: b["status"] for b in r.json()["blocks"]}
    assert states.get("metrics:2") == "same", states


# --------------------------------------------------------------------------- D5 in files


def test_status_checked_in_a_result_file_is_refused(lab) -> None:  # noqa: ANN001
    from cairn.models import Finding

    lena = lab["lena"]
    f = lena.post(f"{P}/findings", json={"title": "Most error is high up"}).json()
    path = next((lab["dir"] / "results").glob("*.md"))
    text = path.read_text()
    assert "status: draft" in text
    path.write_text(text.replace("status: draft", "status: checked"))
    rel = path.relative_to(lab["dir"]).as_posix()
    _ingest(lab, rel)
    row = lab["db"].get(Finding, f["id"])
    assert row.status == "draft" and row.checked_by_user_id is None
    probs = {p["path"]: p["error"] for p in _problems(lab)}
    assert "needs a check in the app" in probs[rel]
    # an app write later: the file never says "checked" without the note on Vault health
    r = lena.patch(f"{P}/findings/{f['id']}", json={"title": "Most error is high up, again"})
    assert r.status_code == 200, r.text
    path = next((lab["dir"] / "results").glob("*.md"))
    rel = path.relative_to(lab["dir"]).as_posix()
    probs = {p["path"]: p["error"] for p in _problems(lab)}
    assert "status: draft" in path.read_text() or "needs a check" in probs.get(rel, "")
    # a new hand-made result that says it is checked starts as a draft
    (lab["dir"] / "results" / "hand.md").write_text(
        "---\ntitle: Hand result\nstatus: checked\nchecked_by: tom\ncheck_note: sure\n---\n"
    )
    _ingest(lab, "results/hand.md")
    hand = lab["db"].scalar(select(Finding).where(Finding.title == "Hand result"))
    assert hand.status == "draft" and hand.checked_by_user_id is None


# --------------------------------------------------------------------------- run files


def test_run_file_is_short_and_has_no_check_churn(lab) -> None:  # noqa: ANN001
    from cairn.models import Pointer

    c = lab["lena"]
    run = c.post(
        f"{P}/runs",
        json={"name": "main7-1km", "config": {"model": {"layers": [64, 128, 256]}}},
    ).json()
    meta = {
        "checked_on": "node01",
        "mtime": "2026-11-18T10:00:00Z",
        "format": "zarr",
        "variables": {
            v: {"shape": [1059, 2760, 4800], "chunks": [1, 256, 256], "dims": ["time", "y", "x"]}
            for v in ("tas", "pr", "tasmax")
        },
    }
    r = c.post(
        f"{P}/pointers",
        json={
            "owner_type": "run",
            "owner_id": run["id"],
            "path": "out.zarr",
            "kind": "zarr",
            "meta": meta,
        },
    )
    assert r.status_code == 201, r.text
    f = lab["dir"] / "runs" / "main7-1km.md"
    text = f.read_text()
    assert "checked_on" not in text and "mtime" not in text
    assert "shape: [1059, 2760, 4800]" in text and 'dims: [time, "y", x]' in text
    assert "layers: [64, 128, 256]" in text
    fm_lines = text.split("\n---\n", 1)[0].count("\n")
    assert fm_lines < 40, text
    # reading the file back keeps the check details in the database
    f.write_text(text.replace("format: zarr", "format: zarr3", 1))
    _ingest(lab, "runs/main7-1km.md")
    p = lab["db"].scalar(select(Pointer).where(Pointer.owner_id == run["id"]))
    assert p.meta["format"] == "zarr3"
    assert p.meta["mtime"] == "2026-11-18T10:00:00Z" and p.meta["checked_on"] == "node01"
    assert p.meta["variables"]["tas"]["shape"] == [1059, 2760, 4800]


# --------------------------------------------------------------------------- meetings and tasks

MINUTES = """# Weekly sync 2026-11-13

Attendees: Lena Novak, Tom Berger

## Notes

We looked at the cloud gaps.

## Action items

- [ ] Tom Berger: ask the data provider by 2026-11-24
- [ ] @nina draft the answer to R2.1

## Decisions

- Decision: we use the 1 km grid
"""


def test_meeting_items_tasks_files_and_links(lab, quiet) -> None:  # noqa: ANN001
    from cairn.models import Meeting, Task

    lena, db = lab["lena"], lab["db"]
    m = lena.post(f"{P}/meetings", json={"raw": MINUTES}).json()
    r = lena.post(f"{P}/meetings/{m['id']}/extract")
    assert r.status_code == 200, r.text
    tasks = {t.title: t for t in db.scalars(select(Task))}
    assert "Ask the data provider" in tasks  # no "by 2026-11-24" in the title
    ask = tasks["Ask the data provider"]
    assert str(ask.due_date) == "2026-11-24"
    # the meeting file: one copy of the action items, attendees by handle
    mfile = next((lab["dir"] / "meetings").glob("*.md"))
    text = mfile.read_text()
    assert "## Raw minutes" not in text and text.count("ask the data provider") == 1
    fm, _ = parse_file(text)
    assert "lena" in fm["attendees"] and "tom" in fm["attendees"]
    assert lena.get(f"{P}/meetings/{m['id']}").json()["attendees"][0] == "Lena Novak"
    # links Cairn writes name the meeting file (they work in Obsidian)
    tfile = next(p for p in (lab["dir"] / "tasks").glob("*.md") if "ask-the-data" in p.name)
    assert f"[[{mfile.stem}|" in tfile.read_text()
    assert "[[meeting:" not in tfile.read_text()
    # ticking the box in the file closes the task
    mfile.write_text(text.replace("- [ ] Tom Berger: ask", "- [x] Tom Berger: ask"))
    quiet.apply_changes(engine.vault_root(), {str(mfile)}, now=1.0)
    db.rollback()
    assert db.get(Task, ask.id).status == "done"
    # the pasted text is still there in the app
    assert db.get(Meeting, m["id"]).raw.strip()
    # ticking in the app (PATCH notes) and "Extract again" close a task too
    nina_task = next(t for t in db.scalars(select(Task)) if "R2.1" in t.title)
    notes = lena.get(f"{P}/meetings/{m['id']}").json()["notes"]
    r = lena.patch(
        f"{P}/meetings/{m['id']}",
        json={"notes": notes.replace("- [ ] @nina draft", "- [x] @nina draft")},
    )
    assert r.status_code == 200, r.text
    db.rollback()
    assert db.get(Task, nina_task.id).status == "done"


def test_commenter_moves_the_task_assigned_to_them(lab) -> None:  # noqa: ANN001
    lena, nina, tom = lab["lena"], lab["nina"], lab["tom"]
    t = lena.post(
        f"{P}/tasks", json={"title": "Draft the answer", "assignee_user_id": lab["nina_user"].id}
    ).json()
    r = nina.patch(f"{P}/tasks/{t['id']}", json={"status": "doing"})
    assert r.status_code == 200, r.text and r.json()["status"] == "doing"
    r = nina.post(f"{P}/tasks/{t['id']}/move", json={"status": "done"})
    assert r.status_code == 200, r.text
    # only the status: other changes still need the editor role
    r = nina.patch(f"{P}/tasks/{t['id']}", json={"title": "Mine now"})
    assert r.status_code == 403
    other = lena.post(f"{P}/tasks", json={"title": "Not hers"}).json()
    assert nina.patch(f"{P}/tasks/{other['id']}", json={"status": "doing"}).status_code == 403
    # editors work as before
    assert tom.patch(f"{P}/tasks/{other['id']}", json={"status": "doing"}).status_code == 200


# --------------------------------------------------------------------------- demo in Obsidian


def test_demo_folder_has_no_broken_obsidian_links(settings) -> None:  # noqa: ANN001
    import re

    from cairn import demo
    from cairn.vault import flush_commits

    demo.seed(settings)
    flush_commits()
    pdir = engine.project_dir(demo.DEMO_SLUG)
    files = [
        p
        for p in pdir.rglob("*.md")
        if not ({".git", ".cairn", ".obsidian"} & set(p.relative_to(pdir).parts))
    ]
    names = {p.stem.lower() for p in files} | {
        p.relative_to(pdir).with_suffix("").as_posix().lower() for p in files
    }
    names |= {p.name.lower() for p in pdir.rglob("*") if p.is_file()}
    dups = sorted(
        {p.stem.lower() for p in files if [q.stem.lower() for q in files].count(p.stem.lower()) > 1}
    )
    assert dups == [], dups
    broken: dict[str, int] = {}
    for p in files:
        text = re.sub(r"```.*?```|`[^`\n]*`", "", p.read_text(), flags=re.S)
        for m in re.finditer(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]", text):
            target = m.group(1).strip().lower()
            if target not in names:
                broken[target] = broken.get(target, 0) + 1
    # text a person typed in v1 form may stay; nothing Cairn writes or seeds is broken
    assert broken == {}, broken


def test_custom_properties_are_listed_as_extra(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = lena.post(f"{P}/ideas", json={"title": "Night passes"}).json()
    f = next((lab["dir"] / "ideas").glob("*night-passes.md"))
    f.write_text(
        f.read_text().replace(
            "title: Night passes", "title: Night passes\nmood: hopeful\naliases: [night, dark]"
        )
    )
    _ingest(lab, f.relative_to(lab["dir"]).as_posix())
    r = lena.get(f"{P}/files/entity", params={"type": "idea", "id": idea["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["extra"] == {"mood": "hopeful", "aliases": ["night", "dark"]}
    # an app write keeps them
    lena.patch(f"{P}/ideas/{idea['id']}", json={"status": "planned"})
    assert "mood: hopeful" in f.read_text()


def test_related_links_are_not_extra_properties(lab) -> None:  # noqa: ANN001
    """`related:` is the file key of the link rel "relates" (Cairn writes it), so the item page
    must not list it as an "extra property" with raw [[wikilink]] text (Lite review)."""
    lena = lab["lena"]
    a = lena.post(f"{P}/ideas", json={"title": "Grid at 1 km"}).json()
    b = lena.post(f"{P}/ideas", json={"title": "Grid at 500 m"}).json()
    r = lena.post(
        f"{P}/links",
        json={
            "src_type": "idea",
            "src_id": a["id"],
            "rel": "relates",
            "dst_type": "idea",
            "dst_id": b["id"],
            "note": "same topic",
        },
    )
    assert r.status_code == 201, r.text
    f = next((lab["dir"] / "ideas").glob("*grid-at-1-km.md"))
    assert "related:" in f.read_text()
    # a fresh server has not written this file yet (keys seen in writes are not known)
    engine._SEEN_KEYS.clear()
    r = lena.get(f"{P}/files/entity", params={"type": "idea", "id": a["id"]})
    assert r.status_code == 200, r.text
    assert "related" not in r.json()["extra"]
    assert r.json()["extra"] == {}


def test_first_agent_token_can_be_limited_to_the_project(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    r = lena.post(
        "/api/agents",
        json={
            "name": "My laptop",
            "kind": "claude-code",
            "projects": ["lab"],
            "expires_in_days": 90,
        },
    )
    assert r.status_code == 201, r.text
    tok = r.json()["token"]
    assert tok["projects"] == ["lab"] and tok["expires_at"]
    listed = next(t for t in lena.get("/api/tokens").json() if t["id"] == tok["id"])
    assert listed["projects"] == ["lab"] and listed["expires_at"]
    # without limits: as before (all projects, no expiry)
    r = lena.post("/api/agents", json={"name": "Other", "kind": "custom"})
    assert r.json()["token"]["projects"] is None and r.json()["token"]["expires_at"] is None
    # a project the person is not in is refused
    r = lena.post("/api/agents", json={"name": "Bad", "projects": ["nope"]})
    assert r.status_code == 422
