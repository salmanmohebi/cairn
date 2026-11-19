"""Module P.1, final round: status.md curation (pins in both forms, hide, auto: fill, section text,
metric settings, baseline per group), the summary and its age, limits, snapshot and Markdown."""

from __future__ import annotations

import pytest

from cairn.models import Membership
from cairn.vault import engine
from cairn.vault.fmt import parse_file

P = "/api/projects/lab"


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(lena, slug="lab", name="Snow lab")
    add_member(p, vic, "viewer")
    _ = Membership
    c = login(new_client(), lena)
    ds = [
        c.post(f"{P}/datasets", json={"name": n, "role": r}).json()
        for n, r in (("Alpha grid", "output"), ("Beta obs", "input"), ("Gamma DEM", "auxiliary"))
    ]
    runs = {}
    for name, group, acc in (
        ("cnn-baseline", "cnn", 0.70),
        ("cnn-wide", "cnn", 0.82),
        ("cnn-deep", "cnn", 0.79),
        ("gbm-a", "trees", 0.60),
        ("gbm-b", "trees", 0.66),
    ):
        r = c.post(
            f"{P}/runs",
            json={
                "name": name,
                "group": group,
                "status": "done",
                "metrics": {"val_acc": acc, "loss": 1 - acc},
            },
        )
        assert r.status_code == 201, r.text
        runs[name] = r.json()
    for i in range(8):
        c.post(f"{P}/tasks", json={"title": f"Task {i}"})
    c.post(f"{P}/threads", json={"title": "Which loss?", "body": "?", "category": "question"})
    issue = c.post(f"{P}/issues", json={"title": "Gaps in Beta", "body": "x"}).json()
    return {"c": c, "vic": login(new_client(), vic), "ds": ds, "runs": runs, "issue": issue}


def _status_md() -> tuple[dict, str, str]:
    text = (engine.project_dir("lab") / "status.md").read_text()
    fm, body = parse_file(text)
    return fm, body, text


def test_models_best_baseline_delta_and_counts(lab) -> None:  # noqa: ANN001
    st = lab["c"].get(f"{P}/status").json()
    m = st["models"]
    assert m["metric"] in ("val_acc", "loss")
    st = lab["c"].get(f"{P}/status", params={"metric": "val_acc"}).json()
    groups = {g["group"]: g for g in st["models"]["groups"]}
    cnn = groups["cnn"]
    assert cnn["goal"] == "max" and cnn["best"]["title"] == "cnn-wide"
    assert cnn["baseline"]["title"] == "cnn-baseline"
    assert cnn["delta_pct"] == pytest.approx(17.1, abs=0.1) and cnn["better"] is True
    assert cnn["counts"]["done"] == 3
    # the guess is visible: the direction comes from the name
    assert st["models"]["goal_guessed"] is True
    assert "val_acc" in st["models"]["metrics"]


def test_config_metric_goal_and_baseline_in_status_md(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    r = c.patch(f"{P}/status/config", json={"metric": "loss", "goal": "min"})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["models"]["metric"] == "loss" and st["models"]["goal_guessed"] is False
    fm, _b, _t = _status_md()
    assert fm["models"]["metric"] == "loss" and fm["models"]["goal"] == "min"
    deep = lab["runs"]["cnn-deep"]["id"]
    r = c.patch(f"{P}/status/config", json={"group": "cnn", "baseline": f"run:{deep}"})
    assert r.status_code == 200, r.text
    cnn = next(g for g in r.json()["models"]["groups"] if g["group"] == "cnn")
    assert cnn["baseline"]["title"] == "cnn-deep"
    fm, _b, text = _status_md()
    assert str(fm["models"]["groups"]["cnn"]["baseline"]).startswith("[[")
    # back to automatic
    r = c.patch(f"{P}/status/config", json={"group": "cnn", "baseline": ""})
    cnn = next(g for g in r.json()["models"]["groups"] if g["group"] == "cnn")
    assert cnn["baseline"]["title"] == "cnn-baseline"
    assert "groups" not in _status_md()[0]["models"]
    assert lab["vic"].patch(f"{P}/status/config", json={"metric": "x"}).status_code == 403


def test_hand_written_map_form_hide_and_auto_fill(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    beta = lab["ds"][1]
    text = (
        "---\n"
        "title: Status\n"
        "owner: lena   # my own key and comment\n"
        "data:\n"
        f'  pin: ["[[dataset:{beta["id"]}]]"]\n'
        "  auto: fill\n"
        "next: {}\n"
        "---\n"
        "## Summary\n\nWe are close to the first paper.\n\n"
        "## Next steps\n\nFinish the figures.\n"
    )
    r = c.put(f"{P}/files/raw", json={"path": "status.md", "content": text, "base_sha": None})
    assert r.status_code in (200, 201), r.text
    st = c.get(f"{P}/status").json()
    assert st["summary"] == "We are close to the first paper."
    assert st["next_steps"]["text"] == "Finish the figures."
    names = [i["title"] for i in st["data"]["items"]]
    assert names[0] == "Beta obs" and len(names) == 3  # pin first, then automatic picks (fill)
    assert st["data"]["items"][0]["pinned"] is True and st["data"]["auto_fill"] is True
    # hide one dataset from the automatic picks: written into the same map
    gamma = lab["ds"][2]
    r = c.post(f"{P}/status/hide", json={"ref": f"dataset:{gamma['id']}"})
    assert r.status_code == 200, r.text
    assert "Gamma DEM" not in [i["title"] for i in r.json()["data"]["items"]]
    fm, body, raw = _status_md()
    assert fm["data"]["auto"] == "fill" and len(fm["data"]["hide"]) == 1
    assert "# my own key and comment" in raw  # the person's comment stays
    assert "We are close to the first paper." in body
    # show it again
    r = c.post(f"{P}/status/hide", json={"ref": f"dataset:{gamma['id']}", "hidden": False})
    assert "Gamma DEM" in [i["title"] for i in r.json()["data"]["items"]]
    assert "hide" not in _status_md()[0]["data"]


def test_pins_fold_automatic_picks_and_limits(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    st = c.get(f"{P}/status").json()
    assert len(st["next_steps"]["items"]) == 5 and st["next_steps"]["more"] == 3
    st_full = c.get(f"{P}/status", params={"full": True}).json()
    assert len(st_full["next_steps"]["items"]) == 8
    r = c.post(f"{P}/status/pins", json={"ref": "task:3"})
    sec = r.json()["next_steps"]
    assert [i["title"] for i in sec["items"]] == ["#3 Task 2"] and sec["more"] == 7
    # pin an open question (an issue) and a discussion
    r = c.post(f"{P}/status/pins", json={"ref": f"issue:{lab['issue']['number']}"})
    assert r.status_code == 200, r.text
    q = r.json()["questions"]
    assert q["pinned"] and [i["type"] for i in q["items"]] == ["issue"] and q["more"] == 1
    fm, _b, _t = _status_md()
    assert isinstance(fm["next"], list) and isinstance(fm["questions"], list)


def test_summary_text_age_and_other_sections(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    r = c.put(f"{P}/status/text", json={"section": "summary", "text": "CNN wide is best."})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["summary"] == "CNN wide is best." and st["summary_updated"] is not None
    assert st["stale"] is False
    r = c.put(f"{P}/status/text", json={"section": "data", "text": "Beta is final."})
    assert r.json()["data"]["text"] == "Beta is final."
    fm, body, _raw = _status_md()
    assert body.index("## Summary") < body.index("## Data now")
    assert "summary_updated" in fm
    # change it again: only that section changes
    r = c.put(f"{P}/status/text", json={"section": "summary", "text": "Trees are fast."})
    _fm, body2, _ = _status_md()
    assert "Trees are fast." in body2 and "Beta is final." in body2 and "CNN wide" not in body2
    # empty text removes the section
    r = c.put(f"{P}/status/text", json={"section": "data", "text": ""})
    assert "\n## Data now\n" not in _status_md()[1]
    assert (
        lab["vic"].put(f"{P}/status/text", json={"section": "summary", "text": "x"}).status_code
        == 403
    )


def test_bad_status_md_does_not_break_the_page(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    full = engine.project_dir("lab") / "status.md"
    engine.ensure_folder  # noqa: B018 - the folder exists (project created)
    full.write_text("---\ndata: [unclosed\n---\nHello\n")
    st = c.get(f"{P}/status").json()
    assert st["problem"] and len(st["data"]["items"]) == 3
    r = c.post(f"{P}/status/pins", json={"ref": f"dataset:{lab['ds'][0]['id']}"})
    assert r.status_code == 409  # Cairn does not overwrite a file it cannot read
    assert full.read_text().startswith("---\ndata: [unclosed")


def test_snapshot_and_markdown(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    md = c.get(f"{P}/status/markdown")
    assert md.status_code == 200 and md.text.startswith("# Status of Snow lab")
    assert "## Models" in md.text and "cnn-wide" in md.text
    r = c.post(f"{P}/status/snapshot")
    assert r.status_code == 201, r.text
    path = r.json()["path"]
    assert path.startswith("docs/status-") and path.endswith(".md")
    fm, body = parse_file((engine.project_dir("lab") / path).read_text())
    assert fm["title"].startswith("Status on ") and "cnn-wide" in body
    docs = c.get(f"{P}/docs").json()
    items = docs["items"] if isinstance(docs, dict) else docs
    assert any(d["title"] == fm["title"] for d in items)  # a normal doc now
    assert lab["vic"].post(f"{P}/status/snapshot").status_code == 403
