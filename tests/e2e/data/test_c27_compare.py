"""Scenario 27: compare 2-8 runs: only-differences view, seed folding, copy as CSV/LaTeX.
Web (Playwright), REST and MCP compare_runs."""

from __future__ import annotations

from conftest import P, Person

COMMIT = "abc1234def5678"


def _runs(owner: Person, slug: str) -> dict[str, list[str]]:
    def mk(name: str, lr: float, seed: int, rmse: float, group: str = "lstm") -> str:
        r = owner.api.post(
            P(slug, "/runs"),
            json={
                "name": name,
                "group": group,
                "status": "done",
                "intent": "e2e compare",
                "config": {"lr": lr, "layers": 2},
                "seed": seed,
                "metrics": {"val_rmse": rmse, "mae": 0.5},
                "code": {"commit": COMMIT, "dirty": False},
            },
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    a = [mk(f"lstm lr0.01 s{s}", 0.01, s, 0.20 + s / 1000) for s in (1, 2, 3)]
    b = [mk("lstm lr0.1 s1", 0.1, 1, 0.30)]
    return {"a": a, "b": b}


def test_27_compare_rest_mcp(owner: Person) -> None:
    slug = owner.project()
    ids = _runs(owner, slug)
    all_ids = ids["a"] + ids["b"]
    cmp = owner.api.get(P(slug, "/runs/compare"), params={"ids": ",".join(all_ids)}).json()
    # seed folding: 3 seeds -> one column
    assert len(cmp["columns"]) == 2, cmp["columns"]
    assert sorted(c["seeds"] for c in cmp["columns"]) == [1, 3]
    rows = {r["key"]: r for r in cmp["config"] + cmp["metrics"] + cmp["details"]}
    assert any("lr" in k for k in rows), rows.keys()
    lr = next(r for k, r in rows.items() if k.endswith("lr"))
    assert lr["differs"] is True
    layers = next(r for k, r in rows.items() if k.endswith("layers"))
    assert layers["differs"] is False
    rm = next(r for k, r in rows.items() if "val_rmse" in k)
    assert rm["spread"] and rm["spread"][[c["seeds"] for c in cmp["columns"]].index(3)] > 0
    # no folding: 4 columns
    each = owner.api.get(
        P(slug, "/runs/compare"), params={"ids": ",".join(all_ids), "fold_seeds": "false"}
    ).json()
    assert len(each["columns"]) == 4
    # text formats, only differences by default
    csv = owner.api.get(
        P(slug, "/runs/compare"), params={"ids": ",".join(all_ids), "format": "csv"}
    )
    assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"]
    assert "lr" in csv.text and "layers" not in csv.text, csv.text
    full = owner.api.get(
        P(slug, "/runs/compare"),
        params={"ids": ",".join(all_ids), "format": "csv", "all_rows": "true"},
    ).text
    assert "layers" in full
    tex = owner.api.get(
        P(slug, "/runs/compare"), params={"ids": ",".join(all_ids), "format": "latex"}
    ).text
    assert "\\begin{tabular" in tex and "\\pm" in tex, tex
    md = owner.api.get(
        P(slug, "/runs/compare"), params={"ids": ",".join(all_ids), "format": "md"}
    ).text
    assert md.count("|") > 4
    # limits: 1 run or 9 runs refused with a clear message
    one = owner.api.get(P(slug, "/runs/compare"), params={"ids": all_ids[0]})
    assert one.status_code == 422 and "2 to 8" in one.text
    # MCP twin
    m = owner.mcp()
    err, ans = m.call("compare_runs", project=slug, runs=all_ids)
    assert not err, ans
    assert "lr" in str(ans) and "0.2" in str(ans)
    assert "layers" not in str(ans.get("markdown") or ans.get("table") or "")


def test_27_compare_web(owner: Person, browser) -> None:
    from conftest import page_for

    slug = owner.project()
    ids = _runs(owner, slug)
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/experiments")
    # the 3 seeds show as one folded row; pick it and the other run
    page.get_by_label("(3 seeds) to compare").check()
    page.get_by_label("Pick lstm lr0.1 s1 to compare").check()
    page.get_by_role("region", name="Runs to compare").get_by_role("button", name="Compare").click()
    page.wait_for_url("**/experiments/compare**")
    table = page.get_by_role("region", name="Runs side by side")
    table.wait_for()
    text = table.inner_text()
    assert "lr" in text and "val_rmse" in text
    assert "layers" not in text  # only differences by default
    page.get_by_role("radio", name="All rows").click() if page.get_by_role(
        "radio", name="All rows"
    ).count() else page.get_by_text("All rows").click()
    assert "layers" in table.inner_text()
    page.get_by_role("button", name="More actions").click()
    page.get_by_role("menuitem", name="Copy as CSV").click()
    page.get_by_text("Copied as CSV.").first.wait_for()
    clip = page.evaluate("navigator.clipboard.readText()")
    assert "lr" in clip and "val_rmse" in clip, clip
    page.get_by_role("button", name="More actions").click()
    page.get_by_role("menuitem", name="Copy as LaTeX").click()
    page.get_by_text("Copied as LaTeX.").first.wait_for()
    clip = page.evaluate("navigator.clipboard.readText()")
    assert "tabular" in clip, clip
