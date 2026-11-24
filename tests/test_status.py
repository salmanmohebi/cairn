"""Module P: "Where we stand" (GET /status), pins in status.md (still read, no routes) and
briefing(detail="full") for agents. Presentations were removed."""

from __future__ import annotations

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
        "lena": lena,
        "p": p,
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
    st = c.get(f"{P}/status").json()
    line = next(i for i in st["data"]["items"] if i["title"] == "ERA5 daily")["line"]
    assert "{" not in line, line
    assert "25 km, daily" in line and "2015-01-01 to 2022-12-31" in line and "The Alps" in line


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
    assert len(st["next_steps"]["items"]) <= 5 and st["next_steps"]["more"] >= 3


def test_pins_in_status_md_are_still_read(lab, db) -> None:  # noqa: ANN001
    """Pins have no routes any more, but pins written in status.md (by hand or before) still
    show first; a person's text stays."""
    from cairn.auth import FULL_SCOPES, Actor
    from cairn.models import Project
    from cairn.status import set_pin

    c = lab["c"]
    bad = lab["runs"][2]
    for path in ("pins", "hide", "config", "snapshot"):
        assert c.post(f"{P}/status/{path}", json={}).status_code in (404, 405), path
    assert c.patch(f"{P}/status/config", json={}).status_code in (404, 405)
    db.rollback()
    actor = Actor(user=lab["lena"], scopes=FULL_SCOPES)
    set_pin(db, db.get(Project, lab["p"].id), actor, f"run:{bad['id']}", True)
    db.commit()
    full = engine.project_dir("lab") / "status.md"
    fm, _body = parse_file(full.read_text())
    assert len(fm["models"]) == 1 and str(fm["models"][0]).startswith("[[")
    st = c.get(f"{P}/status").json()
    assert [i["title"] for i in st["models"]["pinned"]] == ["unet-bad"]
    text = full.read_text() + "\n## Data now\n\nWe use ERA5 only.\n"
    cur = c.get(f"{P}/files/raw", params={"path": "status.md"}).json()
    c.put(f"{P}/files/raw", json={"path": "status.md", "content": text, "base_sha": cur["sha256"]})
    assert c.get(f"{P}/status").json()["data"]["text"] == "We use ERA5 only."
    # the summary text is still edited on Home (PUT /status/text)
    r = c.put(f"{P}/status/text", json={"section": "summary", "text": "Masks help."})
    assert r.status_code == 200 and r.json()["summary"] == "Masks help."
    assert (
        lab["vic"].put(f"{P}/status/text", json={"section": "summary", "text": "x"}).status_code
        == 403
    )


def test_open_questions_are_discussions_only(lab) -> None:  # noqa: ANN001
    """Issues are not questions: they show on the Data page. Home "Open questions" = threads."""
    c = lab["c"]
    r = c.post(f"{P}/issues", json={"title": "NaN borders", "kind": "data_bug"})
    assert r.status_code == 201, r.text
    q = c.post(
        f"{P}/threads", json={"title": "Train on 2020?", "body": "?", "category": "question"}
    )
    assert q.status_code == 201
    items = c.get(f"{P}/status").json()["questions"]["items"]
    assert {i["type"] for i in items} == {"thread"}
    assert any(i["title"].endswith("Train on 2020?") for i in items)
    assert not any("NaN borders" in i["title"] for i in items)


def test_briefing_full_has_where_we_stand(lab) -> None:  # noqa: ANN001
    tok = lab["tok"].token
    out = run_tool("briefing", tok, project="lab", detail="full")
    st = out["where_we_stand"]
    assert st["models"]["groups"][0]["best"]["title"] == "unet-big"
    assert st["url"].endswith("/p/lab")
    assert "start_here" in out["full"] and "you_are_here" not in out
    short = run_tool("briefing", tok, project="lab")
    assert "where_we_stand" not in short and "full" not in short
