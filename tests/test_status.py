"""Module P: the Status page API, pins in status.md, presentations (Marp Markdown) and the MCP
tools get_status, make_presentation and add_slide."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from cairn.mcp_server import run_tool
from cairn.models import Finding, Membership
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
    gus = make_user("gus@example.org", "Gus")
    p = make_project(lena, slug="lab", name="Snow lab")
    add_member(p, vic, "viewer")
    m = add_member(p, gus, "guest")
    m = db.scalar(select(Membership).where(Membership.id == m.id))
    m.scopes = ["results"]
    db.commit()
    c = login(new_client(), lena)
    ds = c.post(f"{P}/datasets", json={"name": "ERA5 daily", "description": "Daily fields."})
    c.post(f"{P}/datasets", json={"name": "Old grid", "status": "legacy"})
    runs = []
    for name, group, rmse in (
        ("baseline-a", "unet", 0.5),
        ("unet-big", "unet", 0.3),
        ("unet-bad", "unet", 0.9),
    ):
        r = c.post(f"{P}/runs", json={"name": name, "group": group, "metrics": {"rmse": rmse}})
        assert r.status_code == 201, r.text
        runs.append(r.json())
    c.post(f"{P}/runs", json={"name": "crashed", "group": "unet", "status": "failed"})
    f = c.post(
        f"{P}/findings",
        json={"title": "Masks help", "body": "RMSE drops by 17%.", "status": "draft"},
    ).json()
    # final round (decision D5): the author cannot check their own result, so mark it here
    row = db.get(Finding, f["id"])
    row.status, row.check_note, row.checked_by_user_id = "checked", "reran it", vic.id
    db.commit()
    f["status"] = "checked"
    c.post(f"{P}/findings", json={"title": "Draft idea", "status": "draft"})
    c.post(
        f"{P}/attachments",
        data={"target_type": "finding", "target_id": f["id"], "caption": "RMSE by month"},
        files={"file": ("plot.png", PNG, "image/png")},
    )
    c.post(f"{P}/decisions", json={"title": "Use 1 km grid", "status": "accepted"})
    c.post(f"{P}/decisions", json={"title": "Maybe 5 km", "status": "proposed"})
    c.post(f"{P}/tasks", json={"title": "Write methods", "status": "doing"})
    c.post(f"{P}/tasks", json={"title": "Done thing", "status": "done"})
    c.post(f"{P}/threads", json={"title": "Which loss?", "body": "?"})
    return {
        "c": c,
        "vic": login(new_client(), vic),
        "gus": login(new_client(), gus),
        "tok": make_agent_token(lena),
        "ds": ds.json(),
        "runs": runs,
        "finding": f,
    }


def test_status_sections(lab) -> None:  # noqa: ANN001
    r = lab["vic"].get(f"{P}/status")
    assert r.status_code == 200, r.text
    st = r.json()
    assert [i["title"] for i in st["data"]["items"]] == ["ERA5 daily"] and st["data"]["hidden"] == 1
    assert st["models"]["metric"] == "rmse" and st["models"]["goal"] == "min"
    g = st["models"]["groups"][0]
    assert g["best"]["title"] == "unet-big" and g["baseline"]["title"] == "baseline-a"
    assert g["metrics"] == [{"name": "rmse", "best": 0.3, "baseline": 0.5}]
    assert st["models"]["hidden"] == 1  # the failed run
    assert [i["title"] for i in st["results"]["items"]] == ["Masks help"]
    assert st["results"]["items"][0]["extra"]["figure"]["caption"] == "RMSE by month"
    assert st["results"]["hidden"] == 1
    assert [i["title"].endswith("Use 1 km grid") for i in st["decisions"]["items"]] == [True]
    assert [i["title"].endswith("Write methods") for i in st["next_steps"]["items"]] == [True]
    assert any(i["title"].endswith("Which loss?") for i in st["questions"]["items"])
    assert st["can_edit"] is False
    assert lab["c"].get(f"{P}/status").json()["can_edit"] is True
    # drafts on demand
    st = lab["vic"].get(f"{P}/status", params={"drafts": True}).json()
    assert {i["title"] for i in st["results"]["items"]} == {"Masks help", "Draft idea"}


def test_guest_sees_only_their_part(lab) -> None:  # noqa: ANN001
    st = lab["gus"].get(f"{P}/status").json()
    assert [i["title"] for i in st["results"]["items"]] == ["Masks help"]
    assert st["data"]["items"] == [] and st["models"]["groups"] == []
    assert st["decisions"]["items"] == [] and st["next_steps"]["items"] == []


def test_pins_live_in_status_md(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    bad = lab["runs"][2]
    r = c.post(f"{P}/status/pins", json={"ref": f"run:{bad['id']}"})
    assert r.status_code == 200, r.text
    assert [i["title"] for i in r.json()["models"]["pinned"]] == ["unet-bad"]
    r = c.post(f"{P}/status/pins", json={"ref": f"dataset:{lab['ds']['id']}"})
    assert r.json()["data"]["pinned"] is True
    assert r.json()["can_edit"] is True  # the page keeps its edit buttons after a pin
    full = engine.project_dir("lab") / "status.md"
    fm, _body = parse_file(full.read_text())
    assert len(fm["models"]) == 1 and str(fm["models"][0]).startswith("[[")
    # a person edits status.md by hand: their text shows in the section
    text = full.read_text() + "\n## Data now\n\nWe use ERA5 only.\n"
    cur = c.get(f"{P}/files/raw", params={"path": "status.md"}).json()
    c.put(f"{P}/files/raw", json={"path": "status.md", "content": text, "base_sha": cur["sha256"]})
    assert c.get(f"{P}/status").json()["data"]["text"] == "We use ERA5 only."
    r = c.post(f"{P}/status/pins", json={"ref": f"run:{bad['id']}", "pinned": False})
    assert r.json()["models"]["pinned"] == []
    assert "We use ERA5 only." in full.read_text()  # the person's text stays
    assert lab["vic"].post(f"{P}/status/pins", json={"ref": f"run:{bad['id']}"}).status_code == 403
    # final round: tasks (next steps), discussions and issues (open questions) can be pinned too
    r = c.post(f"{P}/status/pins", json={"ref": "task:1"})
    assert r.status_code == 200, r.text
    assert r.json()["next_steps"]["pinned"] is True
    doc = c.post(f"{P}/docs", json={"title": "Notes"})
    assert doc.status_code == 201, doc.text
    r = c.post(f"{P}/status/pins", json={"ref": f"doc:{doc.json()['id']}"})
    assert r.status_code == 422  # a doc is not on the Status page


def test_presentation_from_status_and_add_slide(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    r = c.post(f"{P}/presentations", json={"title": "Group meeting"})
    assert r.status_code == 201, r.text
    deck = r.json()
    assert deck["path"] == "presentations/group-meeting.md" and deck["slides"] >= 5
    assert deck["url"] == "/p/lab/presentations/group-meeting"  # the deck page (web)
    text = (engine.project_dir("lab") / deck["path"]).read_text()
    fm, body = parse_file(text)
    assert fm["marp"] is True and fm["paginate"] is True and fm["title"] == "Group meeting"
    assert "## Models" in body and "| unet | unet-big | 0.3 | baseline-a | 0.5 |" in body
    assert f"[//]: # (cairn:ref finding:{lab['finding']['id']})" in body
    # markers are never HTML comments (Marp speaker notes); the only comments are directives
    comments = re.findall(r"<!--(.*?)-->", body, flags=re.S)
    assert comments and all(re.match(r"^\s*_?(class|paginate):", x) for x in comments), comments
    assert "/attachments/" in body  # the result's figure
    r = c.post(
        f"{P}/presentations/slides",
        json={"deck": "group-meeting", "ref": f"run:{lab['runs'][1]['id']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["slides"] == deck["slides"] + 1
    r = c.post(f"{P}/presentations/slides", json={"deck": "group-meeting", "markdown": "## Thanks"})
    assert r.json()["slides"] == deck["slides"] + 2
    lst = lab["vic"].get(f"{P}/presentations").json()
    assert [d["title"] for d in lst] == ["Group meeting"]
    assert lab["vic"].post(f"{P}/presentations", json={"title": "x"}).status_code == 403
    r = c.post(f"{P}/presentations/slides", json={"deck": "nope", "markdown": "x"})
    assert r.status_code == 404


def test_mcp_tools(lab) -> None:  # noqa: ANN001
    tok = lab["tok"].token
    st = run_tool("get_status", tok, project="lab")
    assert st["models"]["groups"][0]["best"]["title"] == "unet-big"
    assert st["url"].endswith("/p/lab/status")
    d = run_tool(
        "make_presentation",
        tok,
        project="lab",
        title="Talk",
        source="refs",
        refs=[f"finding:{lab['finding']['id']}"],
    )
    assert d["path"] == "presentations/talk.md" and d["slides"] == 2
    d = run_tool("add_slide", tok, project="lab", deck="talk", markdown="## End")
    assert d["slides"] == 3


def test_empty_presentation_has_only_the_title_slide(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    r = c.post(f"{P}/presentations", json={"title": "Lab talk", "source": "empty"})
    assert r.status_code == 201, r.text
    deck = r.json()
    assert deck["slides"] == 1 and deck["url"] == "/p/lab/presentations/lab-talk"
    r = c.post(
        f"{P}/presentations/slides", json={"deck": "lab-talk", "ref": f"run:{lab['runs'][1]['id']}"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["slides"] == 2
    text = (engine.project_dir("lab") / "presentations/lab-talk.md").read_text()
    assert f"[//]: # (cairn:ref run:{lab['runs'][1]['id']})" in text


def test_dataset_line_is_plain_text(lab) -> None:  # noqa: ANN001
    """Card values that are objects (resolution, coverage) show as short text, not as a dict."""
    c = lab["c"]
    ds = lab["ds"]
    r = c.patch(
        f"{P}/datasets/{ds['id']}",
        json={
            "card": {
                "summary": "Daily fields.",
                "resolution": {"spatial": "25 km", "temporal": "daily"},
                "temporal_coverage": {"start": "2015-01-01", "end": "2022-12-31"},
                "spatial_coverage": {"description": "The Alps"},
            }
        },
    )
    assert r.status_code == 200, r.text
    r = c.post(f"{P}/status/pins", json={"ref": f"dataset:{ds['id']}"})
    line = r.json()["data"]["items"][0]["line"]
    assert "{" not in line, line
    assert "25 km, daily" in line and "2015-01-01 to 2022-12-31" in line and "The Alps" in line


def test_deck_figure_uses_the_path_in_the_folder(lab) -> None:  # noqa: ANN001
    """Regression (audit round 2): the figure of a result slide is a relative path in the
    project folder, so the deck works in Obsidian and Marp CLI too (not an app API URL)."""
    c = lab["c"]
    deck = c.post(f"{P}/presentations", json={"title": "Figures"}).json()
    body = (engine.project_dir("lab") / deck["path"]).read_text()
    assert "](../attachments/" in body and "/api/projects/" not in body
    att = next((engine.project_dir("lab") / "attachments").iterdir()).name
    assert f"../attachments/{att}" in body


def test_refresh_presentation_from_data(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    deck = c.post(f"{P}/presentations", json={"title": "Weekly"}).json()
    full = engine.project_dir("lab") / deck["path"]
    text = full.read_text()
    assert "[//]: # (cairn:data models sha:" in text and "[//]: # (cairn:end)" in text
    assert f"(cairn:data item:finding:{lab['finding']['id']} sha:" in text
    # nothing changed: nothing to do
    r = c.post(f"{P}/presentations/refresh", json={"deck": "weekly"})
    assert r.status_code == 200, r.text
    assert r.json()["diff"] == "", r.json()["diff"]
    assert not r.json()["written"]
    # new data, and a person edits the decisions list and the text outside blocks
    c.post(f"{P}/runs", json={"name": "unet-best", "group": "unet", "metrics": {"rmse": 0.1}})
    c.post(f"{P}/decisions", json={"title": "Use daily data", "status": "accepted"})
    head, tail = text.split("## Decisions", 1)
    tail = tail.replace("Use 1 km grid", "Use 1 km grid (agreed on Monday)", 1)
    assert "(agreed on Monday)" in tail
    edited = head + "## Decisions" + tail
    edited = edited.replace("## Models", "## Models we tried")
    full.write_text(edited)
    dry = c.post(f"{P}/presentations/refresh", json={"deck": "weekly"}).json()
    status = {b["key"]: b["status"] for b in dry["blocks"]}
    assert status["models"] == "update" and status["decisions"] == "edited"
    assert "unet-best" in dry["diff"] and not dry["written"]
    assert full.read_text() == edited  # a dry run writes nothing
    done = c.post(f"{P}/presentations/refresh", json={"deck": "weekly", "dry_run": False}).json()
    assert done["written"]
    after = full.read_text()
    assert "unet-best" in after and "## Models we tried" in after
    assert "(agreed on Monday)" in after and "Use daily data" not in after  # kept mine
    taken = c.post(
        f"{P}/presentations/refresh",
        json={"deck": "weekly", "dry_run": False, "take": ["decisions"]},
    ).json()
    assert taken["written"] and "Use daily data" in full.read_text()
    assert lab["vic"].post(f"{P}/presentations/refresh", json={"deck": "weekly"}).status_code == 403
    out = run_tool("refresh_presentation", lab["tok"].token, project="lab", deck="weekly")
    assert out["written"] is False


def test_status_deck_is_not_noisy(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    welcome = c.post(
        f"{P}/threads",
        json={"title": "Welcome! How we work", "body": "Hi", "category": "announcement"},
    )
    assert welcome.status_code == 201, welcome.text
    for i in range(7):
        c.post(f"{P}/tasks", json={"title": f"Task {i}"})
    c.post(
        f"{P}/datasets",
        json={
            "name": "Alps DEM",
            "card": {"spatial_coverage": {"bbox": [5.0, 43.5, 16.5, 48.5], "crs": "EPSG:4326"}},
        },
    )
    st = c.get(f"{P}/status").json()
    assert "Welcome! How we work" not in [i["title"] for i in st["questions"]["items"]]
    assert all("43.5" not in (i.get("line") or "") for i in st["data"]["items"])
    deck = c.post(f"{P}/presentations", json={"title": "Noise"}).json()
    body = (engine.project_dir("lab") / deck["path"]).read_text()
    nxt = body.split("## Next steps", 1)[1]
    assert nxt.count("\n- ") <= 6 and "more on the Tasks page" in nxt
