"""Module P.2, final round: the "from Status" deck template, Marp format rules, data blocks with
"keep mine" (pinned), frozen decks, stale numbers, deck info and lint, talk history, duplicate,
slides at a position, figures, and the presentations index."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from cairn.mcp_server import run_tool
from cairn.models import Finding, Presentation
from cairn.presentations import split_slides
from cairn.vault import engine
from cairn.vault.fmt import parse_file

P = "/api/projects/lab"
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00"
    b"\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login, make_agent_token):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(lena, slug="lab", name="Snow lab")
    add_member(p, vic, "viewer")
    c = login(new_client(), lena)
    ds = c.post(f"{P}/datasets", json={"name": "ERA5 daily", "description": "Daily fields."}).json()
    issue = c.post(
        f"{P}/issues",
        json={
            "title": "Missing days",
            "body": "x",
            "affects": [{"type": "dataset", "id": ds["id"]}],
        },
    ).json()
    runs = {}
    for name, rmse in (("persistence-baseline", 1.92), ("unet-v3", 0.84)):
        r = c.post(
            f"{P}/runs",
            json={
                "name": name,
                "group": "downscaling",
                "status": "done",
                "metrics": {"rmse": rmse},
            },
        )
        runs[name] = r.json()
    f = c.post(
        f"{P}/findings",
        json={"title": "Orography explains most gain", "body": "RMSE drops by 0.84 K."},
    ).json()
    row = db.get(Finding, f["id"])
    row.status, row.check_note, row.checked_by_user_id = "checked", "ok", vic.id
    db.commit()
    att = c.post(
        f"{P}/attachments",
        data={"target_type": "finding", "target_id": f["id"], "caption": "Error map"},
        files={"file": ("map.png", PNG, "image/png")},
    ).json()
    c.post(f"{P}/decisions", json={"title": "Use 2 km grid", "status": "accepted"})
    c.post(f"{P}/tasks", json={"title": "Write methods"})
    c.post(
        f"{P}/threads",
        json={"title": "Which loss for extremes?", "body": "?", "category": "question"},
    )
    c.put(f"{P}/status/text", json={"section": "summary", "text": "We downscale ERA5 to 2 km."})
    return {
        "c": c,
        "vic": login(new_client(), vic),
        "tok": make_agent_token(lena),
        "ds": ds,
        "issue": issue,
        "runs": runs,
        "finding": f,
        "att": att,
        "db": db,
    }


def _deck(path: str) -> str:
    return (engine.project_dir("lab") / path).read_text()


def test_status_template_has_the_ten_parts(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    r = c.post(
        f"{P}/presentations",
        json={"title": "Lab meeting", "event": "SDSC lab meeting", "duration": 20},
    )
    assert r.status_code == 201, r.text
    d = r.json()
    text = _deck(d["path"])
    fm, body = parse_file(text)
    assert fm["marp"] is True and fm["theme"] == "cairn" and fm["math"] == "katex"
    assert fm["status"] == "draft" and fm["duration"] == 20 and fm["event"] == "SDSC lab meeting"
    assert fm["freeze"] is False and fm["size"] == "16:9"
    assert any("unet-v3" in s or "run:" in s for s in fm["sources"])  # backlinks for Obsidian
    for heading in (
        "# Lab meeting",
        "## Goal",
        "## TL;DR",
        "## Data now",
        "## Models",
        "## downscaling: unet-v3 vs the baseline",
        "## Orography explains most gain",
        "## Decisions in force",
        "## Where we need input",
        "## Next steps",
        "# Backup",
        "## Backup: all runs",
        "## Backup: open data issues",
    ):
        assert heading in body, heading
    assert "<!-- _class: lead -->" in body
    assert "unet-v3**: rmse ↓ 0.84 vs 1.92 for persistence-baseline (-56.3 %)" in body
    assert "⚠ ERA5 daily: 1 open issue" in body
    assert "| Dataset | Role |" in body  # empty columns are left out
    assert (
        "- Which loss for extremes? (discussion #1)" in body and "- Missing days (issue #1)" in body
    )
    assert "*Figure: Error map*" in body
    # markers are link-reference lines; no HTML comment other than Marp directives
    for cm in re.findall(r"<!--(.*?)-->", body, flags=re.S):
        assert re.match(r"^\s*_?(class|paginate):", cm), cm
    # slides are split by `---` with blank lines around it
    _head, slides = split_slides(text)
    assert len([s for s in slides if s.strip()]) == d["slides"] >= 12
    # nothing changed since: a refresh has nothing to do
    dry = c.post(f"{P}/presentations/refresh", json={"deck": d["path"]}).json()
    assert dry["diff"] == "" and {b["status"] for b in dry["blocks"]} == {"same"}


def test_keep_mine_pins_a_block_and_stale_numbers_warn(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    d = c.post(f"{P}/presentations", json={"title": "Weekly"}).json()
    full = engine.project_dir("lab") / d["path"]
    text = full.read_text()
    # a person edits the decisions block and writes a number by hand under the models table
    text = text.replace("- D1 Use 2 km grid", "- D1 Use 2 km grid (agreed)", 1)
    text = text.replace(
        "| downscaling | unet-v3 | 0.84 | persistence-baseline | 1.92 |\n\n[//]: # (cairn:end)\n",
        "| downscaling | unet-v3 | 0.84 | persistence-baseline | 1.92 |\n\n[//]: # (cairn:end)\n\nUNet v3 reaches 0.84 K.\n",
        1,
    )
    full.write_text(text)
    c.post(
        f"{P}/runs",
        json={
            "name": "unet-v4",
            "group": "downscaling",
            "status": "done",
            "metrics": {"rmse": 0.71},
        },
    )
    c.post(f"{P}/decisions", json={"title": "Train on 2015-2021", "status": "accepted"})
    dry = c.post(f"{P}/presentations/refresh", json={"deck": "weekly"}).json()
    st = {b["key"]: b["status"] for b in dry["blocks"]}
    assert st["decisions"] == "edited" and st["models"] == "update"
    models = next(b for b in dry["blocks"] if b["key"] == "models")
    assert models["slide"] and models["slide"] > 1
    assert any("0.84" in w for w in dry["warnings"]), dry["warnings"]
    # keep mine: the marker gets `pinned`, and the next refresh does not ask again
    r = c.post(
        f"{P}/presentations/refresh",
        json={"deck": "weekly", "dry_run": False, "keep": ["decisions"]},
    )
    assert r.status_code == 200, r.text
    after = full.read_text()
    assert re.search(r"\(cairn:data decisions sha:[0-9a-f]+ pinned\)", after)
    assert "(agreed)" in after and "Train on 2015-2021" not in after and "unet-v4" in after
    assert "UNet v3 reaches 0.84 K." in after  # text outside blocks is never changed
    dry = c.post(f"{P}/presentations/refresh", json={"deck": "weekly"}).json()
    assert {b["key"]: b["status"] for b in dry["blocks"]}["decisions"] == "pinned"
    # take new still works on a pinned block, and removes the pin
    c.post(
        f"{P}/presentations/refresh",
        json={"deck": "weekly", "dry_run": False, "take": ["decisions"]},
    )
    after = full.read_text()
    assert "Train on 2015-2021" in after and not re.search(
        r"cairn:data decisions sha:[0-9a-f]+ pinned", after
    )


def test_frozen_and_presented_decks_are_not_refreshed(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    d = c.post(f"{P}/presentations", json={"title": "Talk"}).json()
    r = c.post(f"{P}/presentations/talk/presented", json={"event": "Group meeting"})
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["status"] == "presented" and len(info["presented"]) == 1
    assert info["presented"][0]["by"] and info["presented"][0]["event"] == "Group meeting"
    fm, _ = parse_file(_deck(d["path"]))
    assert fm["presented"][0]["date"] and fm["status"] == "presented"
    c.post(
        f"{P}/runs",
        json={
            "name": "unet-v9",
            "group": "downscaling",
            "status": "done",
            "metrics": {"rmse": 0.5},
        },
    )
    out = c.post(f"{P}/presentations/refresh", json={"deck": "talk", "dry_run": False}).json()
    assert out["frozen"] is True and not out["written"] and "unet-v9" not in _deck(d["path"])
    # duplicate as a new draft for the next talk
    r = c.post(f"{P}/presentations/talk/duplicate", json={})
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["path"] == "presentations/talk-copy.md" and copy["status"] == "draft"
    fm2, _ = parse_file(_deck(copy["path"]))
    assert "presented" not in fm2 and fm2["title"] == "Talk (copy)"
    out = c.post(f"{P}/presentations/refresh", json={"deck": "talk-copy", "dry_run": False}).json()
    assert out["written"] and "unet-v9" in _deck(copy["path"])
    # meta: freeze, duration
    r = c.patch(
        f"{P}/presentations/talk-copy", json={"freeze": True, "duration": 10, "status": "ready"}
    )
    assert r.status_code == 200, r.text
    assert (
        r.json()["freeze"] is True and r.json()["duration"] == 10 and r.json()["status"] == "ready"
    )
    assert c.post(f"{P}/presentations/refresh", json={"deck": "talk-copy"}).json()["frozen"] is True
    assert (
        lab["vic"].patch(f"{P}/presentations/talk-copy", json={"freeze": False}).status_code == 403
    )
    assert lab["vic"].post(f"{P}/presentations/talk/presented").status_code == 403


def test_add_slide_after_position_with_figure_and_sources(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    d = c.post(f"{P}/presentations", json={"title": "Short", "source": "empty"}).json()
    c.post(f"{P}/presentations/slides", json={"deck": "short", "markdown": "## End"})
    r = c.post(
        f"{P}/presentations/slides",
        json={
            "deck": "short",
            "ref": f"finding:{lab['finding']['id']}",
            "figure": lab["att"]["id"],
            "after": 1,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["slides"] == 3
    text = _deck(d["path"])
    _head, slides = split_slides(text)
    real = [s for s in slides if s.strip()]
    assert "# Short" in real[0] and "Orography" in real[1] and "## End" in real[2]
    assert "](../attachments/" in real[1]
    fm, _ = parse_file(text)
    assert len(fm["sources"]) == 1 and str(fm["sources"][0]).startswith("[[")
    # a figure of another item is refused
    r = c.post(
        f"{P}/presentations/slides",
        json={
            "deck": "short",
            "ref": f"run:{lab['runs']['unet-v3']['id']}",
            "figure": lab["att"]["id"],
        },
    )
    assert r.status_code == 404
    # an image attachment can be its own slide
    r = c.post(
        f"{P}/presentations/slides", json={"deck": "short", "ref": f"attachment:{lab['att']['id']}"}
    )
    assert r.status_code == 200, r.text
    assert "![h:460](../attachments/" in _deck(d["path"])


def test_deck_info_lint_and_index(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    d = c.post(f"{P}/presentations", json={"title": "Lint me", "source": "empty"}).json()
    bad = (
        "## Slide two\n\n![x](https://example.org/x.png)\n\n![y](../attachments/nope.png)\n\n![[fig.png]]\n\n"
        "<!--\nclass: dark\nsay this slowly\n-->\n\n<!-- [agent draft] Say hello -->\n\n"
        "Some text\n---\n\nMore"
    )
    c.post(f"{P}/presentations/slides", json={"deck": "lint-me", "markdown": bad})
    r = c.get(f"{P}/presentations/lint-me")
    assert r.status_code == 200, r.text
    info = r.json()
    msgs = " | ".join(w["message"] for w in info["warnings"])
    assert "another website" in msgs and "not found in the project folder" in msgs
    assert "Obsidian embeds" in msgs and "Marp may read it as a setting" in msgs
    assert "agent draft" in msgs and "add an empty line before" in msgs
    assert info["title"] == "Lint me" and info["duration"] == 15 and info["owner"]
    # the index table follows the files
    rows = lab["db"].scalars(select(Presentation)).all()
    assert [(x.path, x.title) for x in rows] == [(d["path"], "Lint me")]
    assert rows[0].slide_count >= 2
    assert c.get(f"{P}/presentations/nope").status_code == 404
    assert c.get(f"{P}/presentations/..%2Fstatus").status_code in (400, 404)
    lst = lab["vic"].get(f"{P}/presentations").json()
    assert [x["title"] for x in lst] == ["Lint me"] and lst[0]["status"] == "draft"


def test_mcp_tools_use_the_new_module(lab) -> None:  # noqa: ANN001
    tok = lab["tok"].token
    st = run_tool("get_status", tok, project="lab")
    assert st["models"]["groups"][0]["best"]["title"] == "unet-v3"
    d = run_tool("make_presentation", tok, project="lab", title="Agent talk")
    assert d["path"] == "presentations/agent-talk.md" and d["slides"] >= 10
    out = run_tool("refresh_presentation", tok, project="lab", deck="agent-talk")
    assert out["written"] is False and out["frozen"] is False
    lst = run_tool("list_presentations", tok, project="lab")
    assert lst["total"] == 1


def test_demo_status_and_deck(lab) -> None:  # noqa: ANN001
    from cairn.models import Project
    from cairn.presentations import demo_status_and_deck

    db = lab["db"]
    project = db.scalar(select(Project).where(Project.slug == "lab"))
    out = demo_status_and_deck(db, project)
    assert out["deck"].startswith("presentations/group-meeting")
    fm, body = parse_file((engine.project_dir("lab") / "status.md").read_text())
    assert "## Summary" in body and isinstance(fm["models"], dict) and fm["models"]["pin"]
    st = lab["c"].get(f"{P}/status").json()
    assert st["summary"].startswith("The U-Net") and st["models"]["pinned"]
    assert lab["c"].get(f"{P}/presentations").json()[0]["path"] == out["deck"]


def test_deck_info_maps_images_for_the_app(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    c.post(
        f"{P}/presentations",
        json={"title": "Figs", "source": "refs", "refs": [f"finding:{lab['finding']['id']}"]},
    )
    info = c.get(f"{P}/presentations/figs").json()
    assert len(info["images"]) == 1
    src, url = next(iter(info["images"].items()))
    assert src.startswith("../attachments/") and url.endswith(
        f"/attachments/{lab['att']['id']}/download"
    )


def test_shared_deck_keeps_display_front_matter_and_figures(lab, new_client) -> None:  # noqa: ANN001
    c = lab["c"]
    c.post(
        f"{P}/presentations",
        json={"title": "Figs", "source": "refs", "refs": [f"finding:{lab['finding']['id']}"]},
    )
    share = c.post(
        f"{P}/shares", json={"target": {"kind": "entity", "refs": ["file:presentations/figs.md"]}}
    )
    assert share.status_code == 201, share.text
    tok = share.json()["token"]
    anon = new_client()
    att_id = lab["att"]["id"]
    # the finding is not shared, so its figure is not part of the link on its own
    assert anon.get(f"/api/share/{tok}/attachments/{att_id}").status_code in (200, 404)
    item = anon.get(f"/api/share/{tok}/items/file/presentations/figs.md")
    assert item.status_code == 200, item.text
    md = item.json()["markdown"]
    fm, _body = parse_file(md)
    assert fm["marp"] is True and fm["theme"] == "cairn"
    # display keys only: the owner and the sources stay private
    assert "owner" not in fm and "sources" not in fm
    assert f"/api/share/{tok}/attachments/{att_id}" in md
    assert "../attachments/" not in md
    # the figure of the deck loads through the share
    r = anon.get(f"/api/share/{tok}/attachments/{att_id}")
    assert r.status_code == 200 and r.content == PNG
    # an attachment that is not in the deck stays private
    other = c.post(
        f"{P}/attachments",
        data={"target_type": "dataset", "target_id": lab["ds"]["id"]},
        files={"file": ("other.png", PNG + b"other", "image/png")},
    ).json()
    assert anon.get(f"/api/share/{tok}/attachments/{other['id']}").status_code == 404
