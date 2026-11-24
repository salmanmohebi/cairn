"""D3 and D5 (pro round, lane 4).

D3 "Has this been tried?": GET /similar returns up to 3 past items close to a title (rejected
ideas, results that did not work, decisions, open data issues); nothing when nothing is close.

D5 live numbers in docs: GET /live/{type}/{key} (cards and inline values), GET /live-runs (a
```cairn-runs``` table with deltas), POST /docs/{key}/freeze (plain Markdown tables + date) and
GET /docs/{key}/check-numbers (numbers that no run or result backs)."""

from __future__ import annotations

import datetime as dt

import pytest

from cairn.api.live_numbers import parse_block, unlinked_numbers
from cairn.api.similar_items import words

P = "/api/projects/lab"


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    gus = make_user("gus@example.org", "Gus")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, gus, "viewer")
    return {"p": p, "db": db, "lena": login(new_client(), lena), "gus": login(new_client(), gus)}


# --------------------------------------------------------------------------- D3


def test_words() -> None:
    assert words("Try a focal loss for the snow masks") == {"focal", "loss", "snow", "mask"}
    assert "2003" in words("NaN tiles in 2003")


def test_similar_items(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    idea = c.post(f"{P}/ideas", json={"title": "Use a focal loss for snow masks"}).json()
    c.patch(f"{P}/ideas/{idea['number']}", json={"status": "rejected"})
    c.post(
        f"{P}/findings",
        json={"title": "Focal loss does not help on snow masks", "outcome": "negative"},
    )
    c.post(f"{P}/decisions", json={"title": "Keep the MSE loss for snow masks", "decision": "x"})
    c.post(f"{P}/issues", json={"title": "Snow masks have NaN borders"})
    c.post(f"{P}/ideas", json={"title": "Bigger batch size"})
    r = c.get(f"{P}/similar", params={"title": "Focal loss on the snow masks", "kind": "idea"})
    assert r.status_code == 200, r.text
    hits = r.json()
    assert 1 <= len(hits) <= 3
    whys = {h["why"] for h in hits}
    assert "Rejected idea" in whys and "Did not work" in whys
    assert all(h["warn"] for h in hits[:2])
    assert all("Bigger batch" not in h["title"] for h in hits)
    # nothing close: an empty list (the strip hides)
    assert c.get(f"{P}/similar", params={"title": "Write the related work section"}).json() == []
    # too short to say anything
    assert c.get(f"{P}/similar", params={"title": "snow"}).json() == []
    # the item itself is left out when editing
    r = c.get(
        f"{P}/similar",
        params={"title": "Use a focal loss for snow masks", "exclude": f"idea:{idea['id']}"},
    ).json()
    assert all(h["id"] != idea["id"] for h in r)
    # a task only matches tasks as duplicates (and the other kinds as warnings)
    c.post(f"{P}/tasks", json={"title": "Rerun the snow mask baseline"})
    t = c.get(f"{P}/similar", params={"title": "Rerun snow mask baseline", "kind": "task"}).json()
    assert any(h["type"] == "task" for h in t)
    assert not any(
        h["type"] == "task"
        for h in c.get(f"{P}/similar", params={"title": "Rerun snow mask baseline"}).json()
    )
    # viewers can read it too
    assert lab["gus"].get(f"{P}/similar", params={"title": "focal loss snow"}).status_code == 200


# --------------------------------------------------------------------------- D5


def _runs(lab) -> dict:  # noqa: ANN001
    c = lab["lena"]
    out = {}
    for name, rmse, status in [
        ("persistence-baseline", 1.0, "done"),
        ("unet-v1", 0.9, "done"),
        ("unet-v2", 0.8, "done"),
        ("unet-v3", 0.7, "running"),
    ]:
        r = c.post(
            f"{P}/runs",
            json={
                "name": name,
                "group": "unet",
                "status": status,
                "metrics": {"val_rmse": rmse, "val_mae": rmse / 2},
            },
        )
        assert r.status_code == 201, r.text
        out[name] = r.json()
    f = c.post(
        f"{P}/findings",
        json={
            "title": "UNet v2 beats persistence",
            "evidence": [{"type": "run", "id": out["unet-v2"]["id"]}],
        },
    )
    assert f.status_code == 201, f.text
    out["result"] = f.json()
    return out


def test_live_card_and_value(lab) -> None:  # noqa: ANN001
    runs = _runs(lab)
    c = lab["lena"]
    r = c.get(f"{P}/live/run/unet-v2")
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["title"] == "unet-v2" and card["metrics"]["val_rmse"] == 0.8
    assert card["trust"]["label"] and card["affected"] is False
    res = c.get(f"{P}/live/result/{runs['result']['id']}").json()
    assert res["type"] == "finding" and res["metrics"]["val_rmse"] == 0.8
    assert res["metrics_from"]["title"] == "unet-v2"
    assert c.get(f"{P}/live/dataset/x").status_code == 404
    assert c.get(f"{P}/live/run/nope").status_code == 404
    # an open issue on the run turns it orange (affected), also for the result built on it
    c.post(
        f"{P}/issues",
        json={"title": "Bad tiles", "affects": [{"type": "run", "id": runs["unet-v2"]["id"]}]},
    )
    assert c.get(f"{P}/live/run/unet-v2").json()["affected"] is True
    res = c.get(f"{P}/live/result/{runs['result']['id']}").json()
    assert res["affected"] is True and res["issues"][0]["title"] == "Bad tiles"


def test_live_runs_table(lab) -> None:  # noqa: ANN001
    _runs(lab)
    c = lab["lena"]
    t = c.get(
        f"{P}/live-runs", params={"group": "unet", "metric": "val_rmse", "columns": "val_mae"}
    ).json()
    assert t["metric"] == "val_rmse" and t["goal"] == "min"
    assert t["columns"] == ["val_rmse", "val_mae"]
    assert t["baseline"]["title"] == "persistence-baseline"
    names = [r["title"] for r in t["rows"]]
    assert names == ["unet-v2", "unet-v1", "persistence-baseline"]  # best first, running left out
    v2 = t["rows"][0]
    assert round(v2["delta"], 3) == -0.2 and v2["better"] is True
    assert t["rows"][2]["is_baseline"] is True and t["rows"][2]["delta"] is None
    t = c.get(
        f"{P}/live-runs",
        params={"runs": "unet-v3,unet-v1", "baseline": "run:unet-v1", "metric": "val_rmse"},
    ).json()
    assert [r["title"] for r in t["rows"]] == ["unet-v3", "unet-v1"]
    assert round(t["rows"][0]["delta"], 3) == -0.2
    assert parse_block("group: unet\nmetric: val_mae\nlimit: 2\nsort: newest").limit == 2


def _doc(lab, body: str) -> dict:  # noqa: ANN001
    r = lab["lena"].post(f"{P}/docs", json={"title": "Report", "kind": "report", "body": body})
    assert r.status_code == 201, r.text
    return r.json()


def test_freeze_and_check(lab) -> None:  # noqa: ANN001
    runs = _runs(lab)
    body = (
        "# Report\n\n"
        "The best run reached [[run:unet-v2#val_rmse]] RMSE.\n\n"
        f"![[result:{runs['result']['id']}]]\n\n"
        "```cairn-runs\ngroup: unet\nmetric: val_rmse\n```\n\n"
        "Persistence scores 1.03 RMSE and the skill is 56 %.\n\n"
        "In 2003 we used 3 runs. See `0.5` in code.\n"
    )
    doc = _doc(lab, body)
    c = lab["lena"]
    chk = c.get(f"{P}/docs/{doc['id']}/check-numbers").json()
    assert chk["live"] is True
    assert [n["value"] for n in chk["numbers"]] == ["1.03", "56%"]
    # a viewer cannot freeze
    assert (
        lab["gus"].post(f"{P}/docs/{doc['id']}/freeze", json={"base_version": 1}).status_code == 403
    )
    # an old base version is a conflict
    assert c.post(f"{P}/docs/{doc['id']}/freeze", json={"base_version": 9}).status_code == 409
    r = c.post(f"{P}/docs/{doc['id']}/freeze", json={"base_version": doc["version"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["frozen"] == 3
    text = out["doc"]["body"]
    today = dt.date.today().isoformat()
    assert "```cairn-runs" not in text and "![[" not in text and "#val_rmse]]" not in text
    assert f"_Numbers frozen on {today} (group unet)._" in text
    assert "| Run | val_rmse | Δ vs baseline |" in text
    assert "0.8 ([[run:unet-v2|unet-v2]], " in text
    assert "`0.5`" in text
    assert out["doc"]["version"] == doc["version"] + 1  # History keeps the live version
    # nothing live any more: freezing again changes nothing
    r = c.post(f"{P}/docs/{doc['id']}/freeze", json={"base_version": out["doc"]["version"]})
    assert r.json()["frozen"] == 0 and r.json()["doc"]["version"] == out["doc"]["version"]


def test_unlinked_numbers_rules() -> None:
    md = (
        "RMSE 0.81 on [[run:abc]].\n"  # linked
        "We got 0.77 accuracy.\n"
        "Version v1.2.3 and 2026-11-03.\n"
        "1. first item\n"
        "| a | b |\n|---|---|\n| 0.5 | x |\n"
        "$x = 0.3$ and 12 RMSE\n"
    )
    vals = [n["value"] for n in unlinked_numbers(md)]
    assert vals == ["0.77", "0.5", "12"]


# --------------------------------------------------------------------------- data chain


def test_dataset_chain(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    ds = c.post(f"{P}/datasets", json={"name": "Snow maps", "version": "v2"}).json()
    run = c.post(
        f"{P}/runs",
        json={
            "name": "unet-a",
            "status": "done",
            "metrics": {"rmse": 0.8},
            "inputs": [{"type": "dataset", "id": ds["id"]}],
        },
    ).json()
    c.post(f"{P}/runs", json={"name": "other", "status": "done"})
    f = c.post(
        f"{P}/findings",
        json={"title": "UNet works", "evidence": [{"type": "run", "id": run["id"]}]},
    ).json()
    chain = c.get(f"{P}/datasets/{ds['id']}/chain").json()
    assert [r["title"] for r in chain["runs"]] == ["unet-a"]
    assert [x["id"] for x in chain["results"]] == [f["id"]]
    assert chain["results"][0]["run_id"] == run["id"]
    # the version the run used (lane 1 pins it at use), and "changed since" after a new version
    if chain["runs"][0]["version"] is not None:
        assert chain["runs"][0]["version"] == "v2"
        c.patch(f"{P}/datasets/{ds['id']}", json={"version": "v3"})
        chain = c.get(f"{P}/datasets/{ds['id']}/chain").json()
        assert chain["runs"][0]["changed"] is True and chain["changed_count"] == 1
    assert lab["gus"].get(f"{P}/datasets/{ds['id']}/chain").status_code == 200
