"""Module P.1, final round: status.md curation written by hand (pins in both forms, hide, auto:
fill, metric settings, baseline per group), the summary and its age, limits and Markdown. The
pins/hide/config/snapshot routes were removed; Cairn still reads what is in status.md."""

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


def _write(c, text: str) -> None:  # noqa: ANN001
    cur = c.get(f"{P}/files/raw", params={"path": "status.md"})
    sha = cur.json()["sha256"] if cur.status_code == 200 else None
    r = c.put(f"{P}/files/raw", json={"path": "status.md", "content": text, "base_sha": sha})
    assert r.status_code in (200, 201), r.text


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
    _write(c, "---\nmodels:\n  metric: loss\n  goal: min\n---\n")
    st = c.get(f"{P}/status").json()
    assert st["models"]["metric"] == "loss" and st["models"]["goal_guessed"] is False
    deep = lab["runs"]["cnn-deep"]["id"]
    _write(
        c,
        "---\nmodels:\n  metric: loss\n  goal: min\n  groups:\n    cnn:\n"
        f'      baseline: "[[run:{deep}]]"\n---\n',
    )
    st = c.get(f"{P}/status").json()
    cnn = next(g for g in st["models"]["groups"] if g["group"] == "cnn")
    assert cnn["baseline"]["title"] == "cnn-deep"
    assert c.patch(f"{P}/status/config", json={"metric": "x"}).status_code in (404, 405)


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
    # hide one dataset from the automatic picks, by hand in the same map
    gamma = lab["ds"][2]
    _write(
        c, text.replace("  auto: fill\n", f'  auto: fill\n  hide: ["[[dataset:{gamma["id"]}]]"]\n')
    )
    st = c.get(f"{P}/status").json()
    assert "Gamma DEM" not in [i["title"] for i in st["data"]["items"]]
    assert c.post(f"{P}/status/hide", json={"ref": "x"}).status_code in (404, 405)


def test_pins_fold_automatic_picks_and_limits(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    st = c.get(f"{P}/status").json()
    assert len(st["next_steps"]["items"]) == 5 and st["next_steps"]["more"] == 3
    st_full = c.get(f"{P}/status", params={"full": True}).json()
    assert len(st_full["next_steps"]["items"]) == 8
    _write(c, '---\nnext: ["[[task:3]]"]\nquestions: ["[[issue:1]]"]\n---\n')
    st = c.get(f"{P}/status").json()
    sec = st["next_steps"]
    assert [i["title"] for i in sec["items"]] == ["#3 Task 2"] and sec["more"] == 7
    # an issue pinned to the questions (older status.md) is ignored: questions are discussions
    q = st["questions"]
    assert [i["type"] for i in q["items"]] == ["thread"]
    assert c.post(f"{P}/status/pins", json={"ref": "task:3"}).status_code in (404, 405)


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
    r = c.put(f"{P}/status/text", json={"section": "summary", "text": "x"})
    assert r.status_code == 409  # Cairn does not overwrite a file it cannot read
    assert full.read_text().startswith("---\ndata: [unclosed")


def test_markdown_and_no_snapshot(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    md = c.get(f"{P}/status/markdown")
    assert md.status_code == 200 and md.text.startswith("# Status of Snow lab")
    assert "## Models" in md.text and "cnn-wide" in md.text
    assert c.post(f"{P}/status/snapshot").status_code in (404, 405)
