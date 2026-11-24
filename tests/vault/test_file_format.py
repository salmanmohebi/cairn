"""The frozen file format (SPEC-V2 S.5) and "easy to edit by hand" (S.0), PLAN E10-E16:

- golden files: what Cairn writes for an idea, a step by an agent, a submission, project.md
- minimal diff: change one field of a hand-written file -> one line changes
- Obsidian-style files (unquoted wikilinks, Properties lists, own keys) read without problems
- three editor save styles (atomic rename, rewrite in place, CRLF + BOM)
- YAML ambiguity: values such as `no`, `0012`, `1.10`, `10:32`, `[[x]]` survive a round trip
  through Cairn's writer and any YAML 1.1 reader (PyYAML); a seeded random sweep as well
- body sections: unknown headings stay in the text, no empty sections are written
- time zone: times in files are local to `timezone:` in project.md (S.5.2)
- status.md and presentations/*.md are free Markdown files of the folder (module P)
"""

from __future__ import annotations

import difflib
import os
import random
import re
import string
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from cairn.models import Idea, Project, Step
from cairn.vault import engine, reader
from cairn.vault.fmt import dump_yaml, merge_front_matter, parse_file, split_sections

GOLDEN = Path(__file__).parent / "golden"
ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
DAY = re.compile(r"\b20\d\d-\d\d-\d\d\b")


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login, make_agent_token):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    return {
        "p": p,
        "lena": login(new_client(), lena),
        "tom": login(new_client(), tom),
        "agent": make_agent_token(lena),
        "dir": engine.project_dir("lab"),
        "db": db,
    }


def _norm(text: str) -> str:
    """Ids and dates change from run to run: the golden files hold placeholders."""
    text = ULID.sub("<ID>", text)
    text = re.sub(r"\b20\d\d-\d\d-\d\dT\d\d:\d\d(:\d\d)?\b", "<TIME>", text)
    text = re.sub(r"\b20\d\d-\d\d\b", "<MONTH>", DAY.sub("<DAY>", text))
    return text


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("CAIRN_UPDATE_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_norm(text))
    assert _norm(text) == path.read_text(), f"{name} differs from the golden file"


def _ingest(lab, *paths: str) -> None:  # noqa: ANN001
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    for path in paths:
        reader.ingest_path(db, project, path)
    db.commit()
    db.expire_all()


def _problems(lab) -> list[dict]:  # noqa: ANN001
    return reader.problems_of(lab["db"], lab["db"].get(Project, lab["p"].id))


# --------------------------------------------------------------------------- golden files


def test_golden_files(lab) -> None:  # noqa: ANN001
    lena, tom, agent = lab["lena"], lab["tom"], lab["agent"]
    base = "/api/projects/lab"
    ds = lena.post(f"{base}/datasets", json={"name": "Snow maps", "slug": "snow-maps"}).json()
    issue = lena.post(
        f"{base}/issues",
        json={
            "title": "Bad tiles",
            "body": "Some tiles are empty.",
            "affects": [{"type": "dataset", "id": ds["id"]}],
        },
    ).json()
    idea = lena.post(
        f"{base}/ideas",
        json={
            "title": "Mask clouds",
            "body": "Use the mask.",
            "motivation": "Clouds hide snow.",
            "tags": ["data"],
        },
    ).json()
    tom.post(f"{base}/ideas/{idea['number']}/vote", json={"value": 1})
    # an old reaction (reactions have no routes any more; old rows stay in the file)
    from cairn.models import Reaction, User

    db = lab["db"]
    db.rollback()
    tom_id = db.scalar(select(User.id).where(User.email == "tom@example.org"))
    db.add(
        Reaction(
            project_id=lab["p"].id,
            target_type="idea",
            target_id=idea["id"],
            kind="like",
            user_id=tom_id,
        )
    )
    db.commit()
    r = lena.post(
        f"{base}/links",
        json={
            "src_type": "idea",
            "src_id": idea["id"],
            "rel": "relates",
            "dst_type": "issue",
            "dst_id": issue["id"],
        },
    )
    assert r.status_code == 201, r.text
    step = agent and lena.post(
        f"{base}/steps",
        headers=agent,
        json={
            "title": "Regrid ERA5",
            "stage": "data",
            "why": "One grid for all inputs.",
            "how": "cdo remapbil",
            "inputs": [{"type": "dataset", "id": ds["id"]}],
        },
    )
    assert step.status_code < 300, step.text
    files = {
        p.relative_to(lab["dir"]).as_posix(): p.read_text()
        for p in lab["dir"].rglob("*.md")
        if ".git" not in p.parts
    }
    _golden("idea.md", files["ideas/0001-mask-clouds.md"])
    _golden("issue.md", files["issues/0001-bad-tiles.md"])
    step_path = next(p for p in files if p.startswith("steps/"))
    assert re.fullmatch(r"steps/\d{4}-\d\d/\d{4}-\d\d-\d\d-regrid-era5\.md", step_path)
    _golden("step.md", files[step_path])
    _golden("project.md", files["project.md"])
    # a second step with the same title gets -2 (no id in names, S.5.6)
    lena.post(f"{base}/steps", json={"title": "Regrid ERA5", "stage": "data"})
    names = sorted(p.name for p in (lab["dir"] / "steps").rglob("*.md"))
    assert len(names) == 2 and any(n.endswith("-regrid-era5-2.md") for n in names), names


# --------------------------------------------------------------------------- minimal diff


HAND = """---
# my own notes about this idea
title: Mask clouds
status: raw
tags:
- data
- 'clouds'
priority_for_me: "high"   # my own key, with a comment
number: 1
created: {created}
by: lena
id: "{id}"
---

Use the mask.

## Motivation

Clouds hide snow.
"""


def test_minimal_diff_on_a_hand_written_file(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Mask clouds"}).json()
    path = lab["dir"] / "ideas" / "0001-mask-clouds.md"
    hand = HAND.format(id=idea["id"], created=idea["created_at"][:10])
    path.write_text(hand)
    _ingest(lab, "ideas/0001-mask-clouds.md")
    assert _problems(lab) == []
    r = lena.patch(f"/api/projects/lab/ideas/{idea['number']}", json={"status": "planned"})
    assert r.status_code == 200, r.text
    after = path.read_text()
    diff = [
        line
        for line in difflib.unified_diff(hand.splitlines(), after.splitlines(), lineterm="", n=0)
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]
    # one changed line; the comments, the list style, the quotes and the own key stay
    assert diff == ["-status: raw", "+status: planned"], diff


def test_merge_keeps_the_list_style_of_the_file() -> None:
    old = "title: A\ntags:\n- a\n- b\nmine: 1\n"
    out = merge_front_matter(old, {"title": "B", "tags": ["a", "b", "c"]}, {"title", "tags"})
    assert out == "title: B\ntags:\n- a\n- b\n- c\nmine: 1\n"
    old = "title: A\ntags:\n  - a\n"
    out = merge_front_matter(old, {"title": "A", "tags": ["a", "z"]}, {"title", "tags"})
    assert out == "title: A\ntags:\n  - a\n  - z\n"


# --------------------------------------------------------------------------- Obsidian files


OBSIDIAN = """---
title: Fill gaps with nearby days
aliases:
  - gap filling
tags:
  - clouds
  - idea
related: [[0001-bad-tiles]]
part_of:
  - "[[01-get-the-data|Data chapter]]"
cssclasses: wide
upvotes:
  - tom
created: 2026-11-18
---

See [[0001-bad-tiles|the tile issue]] and [[issue:1]].
"""


def test_obsidian_style_file_reads_without_problems(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    lena.post("/api/projects/lab/issues", json={"title": "Bad tiles", "body": "x"})
    path = lab["dir"] / "ideas" / "fill-gaps.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OBSIDIAN)
    _ingest(lab, "ideas/fill-gaps.md")
    db = lab["db"]
    idea = db.scalar(select(Idea).where(Idea.title == "Fill gaps with nearby days"))
    assert idea is not None and idea.score == 1
    probs = [p for p in _problems(lab) if p["path"] == "ideas/fill-gaps.md"]
    # the unquoted [[0001-bad-tiles]] is read as a link; only the missing chapter is a problem
    assert all("01-get-the-data" in p["error"] for p in probs), probs
    from cairn.models import Link

    rels = {lk.rel for lk in db.scalars(select(Link).where(Link.src_id == idea.id))}
    assert "relates" in rels  # `related:` in files is the rel "relates"
    # the person's own keys stay when Cairn writes the file (id and number are added)
    lena.patch(f"/api/projects/lab/ideas/{idea.number}", json={"status": "planned"})
    text = path.read_text()
    assert "aliases:" in text and "cssclasses: wide" in text and "status: planned" in text
    assert "related: [[0001-bad-tiles]]" in text  # what the person typed is never rewritten


# --------------------------------------------------------------------------- editor save styles


@pytest.mark.parametrize("style", ["atomic-rename", "in-place", "crlf-bom"])
def test_editor_save_styles(lab, style) -> None:  # noqa: ANN001
    lena = lab["lena"]
    t = lena.post("/api/projects/lab/tasks", json={"title": "Write it"}).json()
    path = next((lab["dir"] / "tasks").glob("0001-*.md"))
    text = path.read_text().replace("title: Write it", "title: Write it up")
    text = text.rstrip("\n") + "\n\nTyped in an editor.\n"
    if style == "atomic-rename":  # VS Code, vim with backupcopy=no: write a temp file, rename
        tmp = path.with_name(".0001-write-it.md.swp")
        tmp.write_text(text)
        os.replace(tmp, path)
    elif style == "in-place":  # truncate and write the same file
        with path.open("r+") as f:
            f.truncate(0)
            f.write(text)
    else:  # an editor on Windows: CRLF line ends and a byte order mark
        path.write_bytes(("\ufeff" + text.replace("\n", "\r\n")).encode("utf-8"))
    from cairn.vault import watcher

    watcher.apply_changes(engine.vault_root(), {str(path)})
    lab["db"].expire_all()
    from cairn.models import Task

    row = lab["db"].get(Task, t["id"])
    assert row.title == "Write it up" and row.body == "Typed in an editor."
    assert _problems(lab) == []


# --------------------------------------------------------------------------- YAML ambiguity


AMBIGUOUS = [
    "no",
    "No",
    "NO",
    "yes",
    "on",
    "off",
    "y",
    "n",
    "true",
    "False",
    "null",
    "~",
    "",
    "0012",
    "007",
    "1.10",
    "1e3",
    "0x1F",
    "10:32",
    "1:2:3",
    "2026-11-18",
    "2026-11-18T10:32",
    ".nan",
    "-.inf",
    "[[x]]",
    "[[x|#1]]",
    "- a",
    "a: b",
    "#tag",
    "@lena",
    "*bold*",
    "&anchor",
    "!tag",
    "%x",
    "'quoted'",
    '"dq"',
    " lead",
    "trail ",
    "a  b",
    "multi\nline",
    "tab\there",
    "émoji 🌨",
    "back\\slash",
    "{x}",
    "?",
    ":",
    "|",
    ">",
    "=",
    "<<",
]


def _round(value: object) -> object:
    text = dump_yaml({"v": value})
    return yaml.safe_load(text)["v"]


def test_yaml_ambiguous_values_round_trip() -> None:
    for s in AMBIGUOUS:
        assert _round(s) == s, s
        assert _round([s, s]) == [s, s], s
    # wikilinks are always quoted (YAML would read [[x]] as a list in a list)
    assert dump_yaml({"part_of": ["[[01-data]]"]}) == 'part_of:\n  - "[[01-data]]"\n'
    # and the lenient reader recovers an unquoted one
    fm, _ = parse_file("---\nrun: [[unet-a]]\nrel: [[[a]], [[b]]]\n---\n")
    assert fm["run"] == "[[unet-a]]" and fm["rel"] == ["[[a]]", "[[b]]"]


def test_yaml_random_strings_round_trip() -> None:
    """A seeded sweep (no Hypothesis here): random strings from YAML's special characters."""
    rng = random.Random(20261118)
    alphabet = string.ascii_letters + string.digits + " :-#&*!|>'\"%@`,[]{}?~.\n\t\\/=+_é"
    for _ in range(3000):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        if any(ord(c) < 32 and c not in "\n\t" for c in s):
            continue
        assert _round(s) == s, repr(s)
        doc = {"title": s, "tags": [s, "x"], "map": {"k": s}}
        assert yaml.safe_load(dump_yaml(doc)) == doc, repr(s)
        assert parse_file("---\n" + dump_yaml(doc) + "---\n")[0]["title"] == s, repr(s)


# --------------------------------------------------------------------------- body sections


def test_body_section_rule() -> None:
    body = "Main text.\n\n## Notes from me\n\nStays in the main text.\n\n## Motivation\n\nWhy."
    main, secs = split_sections(body, ["Motivation", "Hypothesis"])
    assert main == "Main text.\n\n## Notes from me\n\nStays in the main text."
    assert secs == {"Motivation": "Why."}  # no empty "Hypothesis" section


# --------------------------------------------------------------------------- time zone


def test_times_are_written_in_the_project_time_zone(lab) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    pmd = lab["dir"] / "project.md"
    pmd.write_text(pmd.read_text().replace("timezone: UTC", "timezone: Europe/Zurich"))
    _ingest(lab, "project.md")
    p = db.get(Project, lab["p"].id)
    assert p.settings.get("timezone") == "Europe/Zurich"
    r = lena.post(
        "/api/projects/lab/steps",
        json={"title": "Night run", "stage": "train", "started_at": "2026-11-18T23:30:00Z"},
    )
    assert r.status_code < 300, r.text
    db.rollback()
    step = db.scalar(select(Step).where(Step.title == "Night run"))
    path = engine.vctx.path_of(db, p.id, "step", step.id)
    # 23:30 UTC is 00:30 the next day in Zurich: the local date names the file
    assert path == "steps/2026-11/2026-11-19-night-run.md", path
    fm, _ = parse_file((lab["dir"] / path).read_text())
    assert str(fm["started"]).startswith("2026-11-19") and "00:30" in str(fm["started"])
    # a hand edit of the local time is read back in the project zone (DB stays UTC)
    text = (lab["dir"] / path).read_text().replace("2026-11-19T00:30", "2026-11-19T01:00")
    (lab["dir"] / path).write_text(text)
    _ingest(lab, path)
    step = db.get(Step, step.id)
    got = step.started_at if step.started_at.tzinfo else step.started_at.replace(tzinfo=UTC)
    assert got == datetime(2026, 11, 19, 0, 0, tzinfo=UTC)


def test_bad_time_zone_is_a_problem(lab) -> None:  # noqa: ANN001
    pmd = lab["dir"] / "project.md"
    pmd.write_text(pmd.read_text().replace("timezone: UTC", "timezone: Mars/Olympus"))
    _ingest(lab, "project.md")
    probs = [p for p in _problems(lab) if p["path"] == "project.md"]
    assert probs and "timezone" in probs[0]["error"]


# --------------------------------------------------------------------------- module P files


def test_status_and_decks_are_free_markdown_files(lab) -> None:  # noqa: ANN001
    pdir = lab["dir"]
    (pdir / "status.md").write_text(
        "---\ntitle: Status\nresults: []\n---\n\n## Summary\n\nAll fine.\n"
    )
    deck = pdir / "presentations" / "group-meeting.md"
    deck.parent.mkdir(parents=True, exist_ok=True)
    deck.write_text("---\nmarp: true\ntitle: Group meeting\n---\n\n# Hello\n\n---\n\n## Two\n")
    (pdir / "presentations" / "themes").mkdir(exist_ok=True)
    (pdir / "presentations" / "themes" / "cairn.css").write_text("/* @theme cairn */\n")
    assert reader.kind_of("status.md")[0] == "free"
    assert reader.kind_of("presentations/group-meeting.md")[0] == "free"
    _ingest(lab, "status.md", "presentations/group-meeting.md")
    assert _problems(lab) == []
    db = lab["db"]
    report = reader.rebuild_project(db, pdir, db.get(Project, lab["p"].id))
    db.commit()
    assert report["problems"] == []
    # Cairn never rewrites them (they are not items): bytes stay
    assert deck.read_text().startswith("---\nmarp: true\n")
    reader.export_project(db, db.get(Project, lab["p"].id))
    db.commit()
    assert (pdir / "status.md").read_text().endswith("All fine.\n")


def test_generated_readme_is_kept_after_a_person_edits_it(lab) -> None:  # noqa: ANN001
    readme = lab["dir"] / "README.md"
    assert readme.read_text() == engine.README_TEXT
    readme.write_text(readme.read_text() + "\nOur own note: data is on the cluster.\n")
    lab["lena"].post("/api/projects/lab/tasks", json={"title": "Any write"})
    db = lab["db"]
    db.rollback()
    reader.export_project(db, db.get(Project, lab["p"].id))
    db.commit()
    assert "Our own note" in readme.read_text()  # S.5.16: never regenerated after an edit
